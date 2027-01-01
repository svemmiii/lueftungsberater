"""Replay 30 days of hourly samples. Run with pytest and checkout/tests in PYTHONPATH."""
from datetime import timedelta
import json
import logging
from pathlib import Path
from unittest.mock import patch

from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.helpers.entity_component import EntityComponent
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import async_recorder_block_till_done
from sqlalchemy import func, select

from custom_components.lueftungsberater import language_packs
from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.coordinator import LueftungsberaterRoomCoordinator
from custom_components.lueftungsberater.sensor import RoomAdvisorSensor
from test_v0123_transport import measured


async def test_recorder_load(recorder_mock,hass):
    language_packs._prepare("en")
    platform = EntityComponent(logging.getLogger(__name__), "sensor", hass)
    entry = MockConfigEntry(domain=DOMAIN,data={},subentries_data=[
        {"subentry_type":"room","title":name,"unique_id":None,"data":{}}
        for name in ("stable","changing")])
    entry.add_to_hass(hass)
    sensors=[]
    for room in entry.subentries.values():
        local=LueftungsberaterRoomCoordinator(hass,entry,room)
        obj=RoomAdvisorSensor(entry,room,local)
        obj.hass=hass
        obj.entity_id="sensor."+room.title
        sensors.append((obj,local))

    def counts():
        q = select(StatesMeta.entity_id,func.count()).select_from(States).join(
            StatesMeta,States.metadata_id==StatesMeta.metadata_id
        ).where(StatesMeta.entity_id.in_([s.entity_id for s,c in sensors])).group_by(StatesMeta.entity_id)
        with recorder_mock.get_session() as session:
            return dict(session.execute(q).all())

    stats={}
    start=dt_util.utcnow()-timedelta(days=30)
    try:
        for i in range(720):
            now=start+timedelta(hours=i)
            for s,c in sensors:
                c.data=measured()
                if s.entity_id=="sensor.changing":
                    c.data.values["co2_ppm"]=2200+i%3
                c._present(c.data,now)
                with patch.object(dt_util,"utcnow",lambda:now):
                    if i:
                        s._handle_coordinator_update()
                    else:
                        await platform.async_add_entities([s])
            if i in (23,719):
                await hass.async_block_till_done()
                await async_recorder_block_till_done(hass)
                stats[i+1]=await recorder_mock.async_add_executor_job(counts)
        print("MEASURED",Path(language_packs.__file__).resolve().parents[2].name,json.dumps(stats))
        assert stats[720]["sensor.stable"]==1
        assert stats[720]["sensor.changing"]==720
    finally:
        for s,c in sensors:
            await s.async_remove()
            await c.async_shutdown()

