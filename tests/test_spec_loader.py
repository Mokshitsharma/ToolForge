from pathlib import Path

import pytest

from toolforge.spec_loader import SpecError, load_spec, parse_spec

PETSTORE = str(Path(__file__).parent / "fixtures" / "petstore.yaml")


def test_parses_endpoints_and_metadata():
    api = load_spec(PETSTORE)
    assert api.title == "Petstore"
    assert api.base_url == "https://petstore.example.com/v1"
    assert api.auth.kind == "header" and api.auth.name == "X-API-Key"
    assert {e.op_key for e in api.endpoints} == {
        "listPets",
        "createPet",
        "showPetById",
        "deletePet",
        "put_pets_bulk_tags",  # no operationId: derived from method + path
    }


def test_path_level_ref_params_are_inherited():
    api = load_spec(PETSTORE)
    ep = api.endpoint("deletePet")
    assert [(p.name, p.location, p.type, p.required) for p in ep.params] == [
        ("petId", "path", "integer", True)
    ]


def test_object_body_is_flattened_and_raw_body_is_one_param():
    api = load_spec(PETSTORE)
    create = api.endpoint("createPet")
    assert {p.name: p.required for p in create.params} == {"name": True, "tag": False, "age": False}
    bulk = api.endpoint("put_pets_bulk_tags")
    assert bulk.body_is_raw and [p.type for p in bulk.params] == ["array"]


def test_relative_and_templated_server_urls_are_resolved():
    doc = {
        "openapi": "3.0.0",
        "info": {"title": "t"},
        "servers": [{"url": "/api/v3"}],
        "paths": {"/x": {"get": {}}},
    }
    api = parse_spec(doc, "https://petstore3.swagger.io/api/v3/openapi.json")
    assert api.base_url == "https://petstore3.swagger.io/api/v3"

    doc["servers"] = [{"url": "https://{region}.example.com/", "variables": {"region": {"default": "eu"}}}]
    assert parse_spec(doc).base_url == "https://eu.example.com"


def test_rejects_other_versions():
    with pytest.raises(SpecError):
        parse_spec({"swagger": "1.2", "paths": {}})


def test_ref_cycles_do_not_hang():
    doc = {
        "openapi": "3.0.0",
        "info": {"title": "t"},
        "components": {"schemas": {"Node": {"type": "object", "properties": {"child": {"$ref": "#/components/schemas/Node"}}}}},
        "paths": {"/n": {"post": {"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Node"}}}}}}},
    }
    api = parse_spec(doc)
    assert api.endpoints[0].params[0].name == "child"
