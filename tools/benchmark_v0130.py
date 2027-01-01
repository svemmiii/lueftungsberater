"""Replay workloads against a selected project, without contacting any provider."""
from __future__ import annotations

import asyncio
import gc
import importlib.metadata
import json
from pathlib import Path
import resource
import sqlite3
import statistics
import sys
import tempfile
import time
import tracemalloc
from types import MappingProxyType, SimpleNamespace
import weakref

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import coordinator, language_packs, region_snapshot as data, warning_regions as geo
from custom_components.lueftungsberater.airing import RoomAiringTracker, _tracker_bucket
from custom_components.lueftungsberater.binary_sensor import recommendation_state
from custom_components.lueftungsberater.const import DOMAIN, DATA_OUTSIDE_COORDINATORS
from custom_components.lueftungsberater.engine import evaluate_room
from custom_components.lueftungsberater.models import RoomInput
from custom_components.lueftungsberater.providers import WarningAssessment, WeatherAssessment


def geography(folder, sources):
    path = Path(folder) / "regions.sqlite"
    start, cpu = time.perf_counter(), time.process_time()
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    data.build(path, Path(sources), data.CURRENT)
    assert data.inspect_database(path) == data.CURRENT
    stats = dict(build_s=time.perf_counter()-start, cpu_s=time.process_time()-cpu,
                 growth_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss-before,
                 db_bytes=path.stat().st_size)
    geo._DATABASE = path
    db = sqlite3.connect(path)
    try:
        assert db.execute("pragma integrity_check").fetchone()[0] == "ok"
        keys = [tuple(row[0].split("|",1)) for row in db.execute(
            "select key from region order by length(geometry),key limit 96")]
    finally:
        db.close()
    start = time.perf_counter()
    for _ in range(5):
        for i,k in enumerate(keys):
            geo.coordinate_country(*[(50.7,7.0),(48.1,11.6),(47.0,8.0),(52.2,5.1)][i%4])
            assert geo.geocode_geometry(*k)
    stats["moves_ms"] = 1000*(time.perf_counter()-start)
    stats["slots"] = geo.geocode_geometry.cache_info().currsize
    return stats


def make_local(hass, size):
    entry = ConfigEntry(
        version=1, minor_version=16, domain=DOMAIN, title="Rooms", options={},
        data={"entry_kind":"local","weather_source_mode":"manual","warning_source_mode":"manual",
              "warning_source":"controlled-warning-provider"}, source="user", unique_id=None, discovery_keys=MappingProxyType({}),
        subentries_data=[{"title":"Room "+str(i), "subentry_type":"room","unique_id":None,
                          "data":{"indoor_temperature":"sensor.t", "indoor_humidity":"sensor.h",
                                  "co2_entity":"sensor.co2", "window_entities":["binary_sensor.side","cover.roof"]}}
                         for i in range(size)])
    external = SimpleNamespace(data=SimpleNamespace(
        weather=WeatherAssessment(temperature=17,humidity=65), warnings=WarningAssessment()))
    hass.data.setdefault(DOMAIN,{}).setdefault(DATA_OUTSIDE_COORDINATORS,{})[entry.entry_id]=external
    pairs=[]
    for room in entry.subentries.values():
        tracker=RoomAiringTracker(hass, entry, room)
        tracker._store_readonly=True
        tracker._active=True
        tracker.tracking_started_at=dt_util.utcnow()
        _tracker_bucket(hass,entry.entry_id)[room.subentry_id]=tracker
        tracker._contacts={key:hass.states.get(key) for key in tracker.windows}
        tracker._async_window_changed(None)
        local=coordinator.LueftungsberaterRoomCoordinator(hass,entry,room)
        local._memory_store_readonly=True
        local._started=True
        local.data=local._build_snapshot()
        local._remember_snapshot(local.data)
        pairs.append((local,tracker))
    return entry,pairs,external


async def release(hass, entry, pairs):
    for local,tracker in pairs:
        await local.async_shutdown()
        await tracker.async_stop()
    hass.data[DOMAIN][DATA_OUTSIDE_COORDINATORS].pop(entry.entry_id,None)
    hass.data[DOMAIN].pop(entry.entry_id,None)


def summary(samples):
    return [round(f(samples),3) for f in (statistics.mean,lambda s:statistics.quantiles(s,n=100)[94],max)]


async def rooms(folder):
    hass=HomeAssistant(folder)
    hass.config.language="de"
    language_packs._prepare("de")
    for key,v,unit in (("t","21","°C"),("h","50","%"),("co2","1400","ppm")):
        hass.states.async_set("sensor."+key,v,{"unit_of_measurement":unit})
    hass.states.async_set("binary_sensor.side","off")
    hass.states.async_set("cover.roof","closed",{"current_position":0})
    measurements={}
    for n in (1,5,10,20):
        gc.collect()
        tracemalloc.start()
        entry,pairs,external=make_local(hass,n)
        gc.collect()
        retained,peak=tracemalloc.get_traced_memory()
        tracemalloc.stop()
        row=measurements[n]={"retained_kib":retained/1024,"peak_kib":peak/1024}
        for profile in ("idle","normal","high","window","warning"):
            cpu=[]
            latency=[]
            binary=[]
            for i in range(105):
                if profile=="normal":
                    hass.states.async_set("sensor.co2", str(850+(i*31)%1200), {"unit_of_measurement":"ppm"})
                if profile=="high":
                    hass.states.async_set("sensor.co2", str(1399+i%2), {"unit_of_measurement":"ppm"})
                    hass.states.async_set("sensor.h",str(50+i%25), {"unit_of_measurement":"%"})
                if profile=="window":
                    hass.states.async_set("binary_sensor.side", "on" if i%4==0 else "off")
                    hass.states.async_set("cover.roof","open" if i%4==2 else "closed",
                                          {"current_position":60 if i%4==2 else 0})
                if profile=="warning":
                    external.data.warnings=WarningAssessment(nina_status="danger" if i%2 else "none")
                start,c=time.perf_counter_ns(),time.thread_time_ns()
                cost=0
                for local,tracker in pairs:
                    if profile=="window":
                        tracker._contacts={key:hass.states.get(key) for key in tracker.windows}
                        tracker._async_window_changed(None)
                    local.data=local._build_snapshot()
                    if profile=="window":
                        assert local.data.values["window_open"] == (i%2==0)
                    local._remember_snapshot(local.data)
                    result=local.data.result
                    assert result is not None
                    tick=time.perf_counter_ns()
                    decision=recommendation_state(result)
                    cost+=time.perf_counter_ns()-tick
                    if profile=="warning" and i%2:
                        assert result.safety_lock and decision is False
                elapsed,used=time.perf_counter_ns()-start,time.thread_time_ns()-c
                if i>=5:
                    cpu.append(used/1000/n)
                    latency.append(elapsed/1000/n)
                    binary.append(cost/1000/n)
            row[profile]=dict(cpu=summary(cpu),elapsed=summary(latency),binary=summary(binary))
        await release(hass,entry,pairs)
        del entry,pairs,external,local,tracker
    refs=[]
    for i in range(40):
        entry,pairs,external=make_local(hass,5)
        refs.extend(weakref.ref(c) for c,_ in pairs)
        await release(hass,entry,pairs)
        del entry,pairs,external
        await asyncio.sleep(0)
    gc.collect()
    measurements["retained_after_200"]=sum(ref() is not None for ref in refs)
    await hass.async_stop()
    return measurements


def transitions():
    probes={}
    for key,level,delta in [("co2",900,1),("co2",1000,1),("co2",1400,1),("co2",2000,1),
                            ("indoor_humidity",60,.1),("indoor_humidity",65,.1),
                            ("indoor_temp",23,.1),("indoor_temp",26,.1),
                            ("air_quality","poor",None),("indoor_air_quality","poor",None)]:
        counts=[]
        for other in (750,1399,1600):
            previous=None
            switches=[0]*3
            last=None
            for i in range(120):
                kw=dict(indoor_temp=21,indoor_humidity=50,outdoor_temp=17,outdoor_humidity=65,co2=other)
                kw[key]=(("good","poor") if delta is None else
                         (level,level+delta) if level==2000 else (level-delta,level))[i%2]
                if previous:
                    kw.update(previous_need=previous.decision_need,previous_mode=previous.mode)
                previous=evaluate_room(RoomInput(**kw))
                output=[(previous.color,previous.recommendation_key),
                        (previous.room_status_color,previous.room_recommendation_key),recommendation_state(previous)]
                if last is not None:
                    switches=[v+int(a!=b) for v,a,b in zip(switches,output,last,strict=True)]
                last=output
            counts.append(switches)
        probes[key+"_"+str(level)]=counts
    return probes


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        mode=sys.argv[2]
        print(json.dumps({"ha":importlib.metadata.version("homeassistant"),"project":ROOT.name,
                          mode:geography(folder,sys.argv[3]) if mode=="geo" else
                          transitions() if mode=="edges" else asyncio.run(rooms(folder))}))

