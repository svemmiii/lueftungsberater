"""Catalog discovery, user profile isolation, schema paths and recipient mapping."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.components.frontend import storage
from homeassistant.data_entry_flow import section
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import config_flow, language_packs as packs, notifications
from custom_components.lueftungsberater.localization import recommendation_text


async def test_new_language_and_regional_fallback_without_code_changes(hass, monkeypatch, tmp_path):
    for path in packs._DIRECTORY.glob("*.json"):
        (tmp_path/path.name).write_bytes(path.read_bytes())
    def write(name, data):
        (tmp_path/name).write_text(json.dumps({"common":data}), encoding="utf-8")
    write("fr.json",{"ui_hint":"Aide","rec_open_now":"Ouvrir","ui_room_number":"Pièce {index}"})
    write("fr-CA.json",{"ui_hint":"Aide Canada","ui_room_number":"{broken}"})
    (tmp_path/"nl.json").write_text("{")
    monkeypatch.setattr(packs,"_DIRECTORY",tmp_path)
    monkeypatch.setattr(packs,"_paths",None)
    monkeypatch.setattr(packs,"_catalogs",{})
    langs=await asyncio.gather(*(packs.async_prepare_language(hass,l) for l in ("fr-CA","tr-TR","de-DE","nl","no")))
    assert langs==["fr-ca","tr","de","nl","en"]
    assert packs.card_messages("fr_CA")["hint"]=="Aide Canada"
    assert packs.message("fr-CA","ui_room_number",index=3)=="Pièce 3"
    assert packs.message("fr","ui_setup_title")==packs.message("en","ui_setup_title")
    assert recommendation_text("open_now","fr-CA")=="Ouvrir"
    assert len({recommendation_text("open_now",lang) for lang in langs[:3]})==3
    assert packs.card_messages("nl")["hint"]==packs.card_messages("en")["hint"]
    assert len(packs._catalogs)==6


async def test_real_forms_use_valid_translated_paths(hass):
    for file in Path(packs._DIRECTORY).glob("*.json"):
        data=json.loads(file.read_text())
        schemas=[(config_flow._local_schema(hass),data["config"]["step"],("local","reconfigure")),
                 (config_flow._room_schema(hass),data["config_subentries"]["room"]["step"],("user","reconfigure"))]
        for schema, steps, names in schemas:
            for name in names:
                step=steps[name]
                for marker, value in schema.schema.items():
                    key=str(marker)
                    if isinstance(value,section):
                        group=step["sections"][key]
                        assert group["name"] and group["description"]
                        for field in value.schema.schema:
                            assert group["data"][str(field)], (file,name,key,field)
                    else:
                        assert step["data"][key], (file,name,key)
        assert data["selector"]["warning_source"]["options"]["none"]


async def test_mobile_recipients_get_their_profiles_and_unmapped_uses_system(hass, monkeypatch):
    entities=er.async_get(hass)
    prefs={}
    def mobile(n, language):
        user=f"user{n}"
        entry=MockConfigEntry(domain="mobile_app",data={"user_id":user})
        entry.add_to_hass(hass)
        prefs[user]=SimpleNamespace(data={"language":{"language":language}})
        return entities.async_get_or_create("notify","mobile_app",user,config_entry=entry).entity_id
    first,second=mobile(1,"de-CH"),mobile(2,"tr-TR")
    monkeypatch.setattr(storage,"async_user_store",AsyncMock(side_effect=lambda _,u:prefs[u]))
    group=entities.async_get_or_create("notify","group","house").entity_id
    hass.states.async_set(group,"unknown",{"entity_id":[first,second,first]})
    assert await notifications._target_languages(hass,group)=={"de":[first],"tr":[second]}
    assert await notifications._target_languages(hass,"notify.unknown")=={packs.normalize_language(hass.config.language):["notify.unknown"]}
