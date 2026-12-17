"""GENERATED from schemas/_agent/*.json by tools/gen_schemas.py — do not edit.

Edit the schema, then run `make schemas` (ADR-005 §1.8). Each function
returns its argument, or raises `Rejected` when it does not fit.
Compiled with fastjsonschema 2.22.3 (BSD-3-Clause, (c) Michal Horejsek).
"""

from decimal import Decimal

Rejected = use("rejected@v1").Rejected


class JsonSchemaValueException(Rejected):
    def __init__(self, message, value=None, name=None, definition=None, rule=None):
        super().__init__(message)


JsonSchemaValuesException = JsonSchemaValueException
NoneType = type(None)


def enrich_action(data, custom_formats={}, name_prefix=None):
    if not isinstance(data, (dict)):
        raise JsonSchemaValueException("" + (name_prefix or "data") + " must be object", value=data, name="" + (name_prefix or "data") + "", definition={'description': 'One decision of the reconcile pass of enrich@v1.', 'type': 'object', 'required': ['unitId', 'outcome'], 'properties': {'unitId': {'type': ['string', 'number']}, 'outcome': {'type': 'string'}, 'targetObjectId': {'type': ['string', 'null']}, 'newType': {'type': ['string', 'null']}, 'newName': {'type': ['string', 'null']}, 'update': {'type': ['object', 'null'], 'properties': {'kind': {'type': ['string', 'null']}, 'field': {'type': ['string', 'null']}}}}}, rule='type')
    data_is_dict = isinstance(data, dict)
    if data_is_dict:
        data__missing_keys = set(['unitId', 'outcome']) - data.keys()
        if data__missing_keys:
            raise JsonSchemaValueException("" + (name_prefix or "data") + " must contain " + (str(sorted(data__missing_keys)) + " properties"), value=data, name="" + (name_prefix or "data") + "", definition={'description': 'One decision of the reconcile pass of enrich@v1.', 'type': 'object', 'required': ['unitId', 'outcome'], 'properties': {'unitId': {'type': ['string', 'number']}, 'outcome': {'type': 'string'}, 'targetObjectId': {'type': ['string', 'null']}, 'newType': {'type': ['string', 'null']}, 'newName': {'type': ['string', 'null']}, 'update': {'type': ['object', 'null'], 'properties': {'kind': {'type': ['string', 'null']}, 'field': {'type': ['string', 'null']}}}}}, rule='required')
        data_keys = set(data.keys())
        if "unitId" in data_keys:
            data_keys.remove("unitId")
            data__unitId = data["unitId"]
            if not isinstance(data__unitId, (str, int, float, Decimal)) or isinstance(data__unitId, bool):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".unitId must be string or number", value=data__unitId, name="" + (name_prefix or "data") + ".unitId", definition={'type': ['string', 'number']}, rule='type')
        if "outcome" in data_keys:
            data_keys.remove("outcome")
            data__outcome = data["outcome"]
            if not isinstance(data__outcome, (str)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".outcome must be string", value=data__outcome, name="" + (name_prefix or "data") + ".outcome", definition={'type': 'string'}, rule='type')
        if "targetObjectId" in data_keys:
            data_keys.remove("targetObjectId")
            data__targetObjectId = data["targetObjectId"]
            if not isinstance(data__targetObjectId, (str, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".targetObjectId must be string or null", value=data__targetObjectId, name="" + (name_prefix or "data") + ".targetObjectId", definition={'type': ['string', 'null']}, rule='type')
        if "newType" in data_keys:
            data_keys.remove("newType")
            data__newType = data["newType"]
            if not isinstance(data__newType, (str, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".newType must be string or null", value=data__newType, name="" + (name_prefix or "data") + ".newType", definition={'type': ['string', 'null']}, rule='type')
        if "newName" in data_keys:
            data_keys.remove("newName")
            data__newName = data["newName"]
            if not isinstance(data__newName, (str, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".newName must be string or null", value=data__newName, name="" + (name_prefix or "data") + ".newName", definition={'type': ['string', 'null']}, rule='type')
        if "update" in data_keys:
            data_keys.remove("update")
            data__update = data["update"]
            if not isinstance(data__update, (dict, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".update must be object or null", value=data__update, name="" + (name_prefix or "data") + ".update", definition={'type': ['object', 'null'], 'properties': {'kind': {'type': ['string', 'null']}, 'field': {'type': ['string', 'null']}}}, rule='type')
            data__update_is_dict = isinstance(data__update, dict)
            if data__update_is_dict:
                data__update_keys = set(data__update.keys())
                if "kind" in data__update_keys:
                    data__update_keys.remove("kind")
                    data__update__kind = data__update["kind"]
                    if not isinstance(data__update__kind, (str, NoneType)):
                        raise JsonSchemaValueException("" + (name_prefix or "data") + ".update.kind must be string or null", value=data__update__kind, name="" + (name_prefix or "data") + ".update.kind", definition={'type': ['string', 'null']}, rule='type')
                if "field" in data__update_keys:
                    data__update_keys.remove("field")
                    data__update__field = data__update["field"]
                    if not isinstance(data__update__field, (str, NoneType)):
                        raise JsonSchemaValueException("" + (name_prefix or "data") + ".update.field must be string or null", value=data__update__field, name="" + (name_prefix or "data") + ".update.field", definition={'type': ['string', 'null']}, rule='type')
    return data


def enrich_unit(data, custom_formats={}, name_prefix=None):
    if not isinstance(data, (dict)):
        raise JsonSchemaValueException("" + (name_prefix or "data") + " must be object", value=data, name="" + (name_prefix or "data") + "", definition={'description': 'One knowledge unit of the extract pass of enrich@v1. The program drops the block ids it does not know.', 'type': 'object', 'required': ['statement'], 'properties': {'id': {'type': ['string', 'number', 'null']}, 'statement': {'type': 'string'}, 'entities': {'type': ['array', 'null'], 'items': {'type': 'string'}}, 'sourceBlocks': {'type': ['array', 'null'], 'items': {'type': 'string'}}}}, rule='type')
    data_is_dict = isinstance(data, dict)
    if data_is_dict:
        data__missing_keys = set(['statement']) - data.keys()
        if data__missing_keys:
            raise JsonSchemaValueException("" + (name_prefix or "data") + " must contain " + (str(sorted(data__missing_keys)) + " properties"), value=data, name="" + (name_prefix or "data") + "", definition={'description': 'One knowledge unit of the extract pass of enrich@v1. The program drops the block ids it does not know.', 'type': 'object', 'required': ['statement'], 'properties': {'id': {'type': ['string', 'number', 'null']}, 'statement': {'type': 'string'}, 'entities': {'type': ['array', 'null'], 'items': {'type': 'string'}}, 'sourceBlocks': {'type': ['array', 'null'], 'items': {'type': 'string'}}}}, rule='required')
        data_keys = set(data.keys())
        if "id" in data_keys:
            data_keys.remove("id")
            data__id = data["id"]
            if not isinstance(data__id, (str, int, float, Decimal, NoneType)) or isinstance(data__id, bool):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".id must be string or number or null", value=data__id, name="" + (name_prefix or "data") + ".id", definition={'type': ['string', 'number', 'null']}, rule='type')
        if "statement" in data_keys:
            data_keys.remove("statement")
            data__statement = data["statement"]
            if not isinstance(data__statement, (str)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".statement must be string", value=data__statement, name="" + (name_prefix or "data") + ".statement", definition={'type': 'string'}, rule='type')
        if "entities" in data_keys:
            data_keys.remove("entities")
            data__entities = data["entities"]
            if not isinstance(data__entities, (list, tuple, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".entities must be array or null", value=data__entities, name="" + (name_prefix or "data") + ".entities", definition={'type': ['array', 'null'], 'items': {'type': 'string'}}, rule='type')
            data__entities_is_list = isinstance(data__entities, (list, tuple))
            if data__entities_is_list:
                data__entities_len = len(data__entities)
                for data__entities_x, data__entities_item in enumerate(data__entities):
                    if not isinstance(data__entities_item, (str)):
                        raise JsonSchemaValueException("" + (name_prefix or "data") + ".entities[{data__entities_x}]".format(**locals()) + " must be string", value=data__entities_item, name="" + (name_prefix or "data") + ".entities[{data__entities_x}]".format(**locals()) + "", definition={'type': 'string'}, rule='type')
        if "sourceBlocks" in data_keys:
            data_keys.remove("sourceBlocks")
            data__sourceBlocks = data["sourceBlocks"]
            if not isinstance(data__sourceBlocks, (list, tuple, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".sourceBlocks must be array or null", value=data__sourceBlocks, name="" + (name_prefix or "data") + ".sourceBlocks", definition={'type': ['array', 'null'], 'items': {'type': 'string'}}, rule='type')
            data__sourceBlocks_is_list = isinstance(data__sourceBlocks, (list, tuple))
            if data__sourceBlocks_is_list:
                data__sourceBlocks_len = len(data__sourceBlocks)
                for data__sourceBlocks_x, data__sourceBlocks_item in enumerate(data__sourceBlocks):
                    if not isinstance(data__sourceBlocks_item, (str)):
                        raise JsonSchemaValueException("" + (name_prefix or "data") + ".sourceBlocks[{data__sourceBlocks_x}]".format(**locals()) + " must be string", value=data__sourceBlocks_item, name="" + (name_prefix or "data") + ".sourceBlocks[{data__sourceBlocks_x}]".format(**locals()) + "", definition={'type': 'string'}, rule='type')
    return data


def evolution_update(data, custom_formats={}, name_prefix=None):
    if not isinstance(data, (dict)):
        raise JsonSchemaValueException("" + (name_prefix or "data") + " must be object", value=data, name="" + (name_prefix or "data") + "", definition={'description': 'The refreshed fields evolution@v1 asks for per item. Tags that are no list are ignored by the program.', 'type': 'object', 'required': ['context'], 'properties': {'context': {'type': ['string', 'null']}, 'tags': {}}}, rule='type')
    data_is_dict = isinstance(data, dict)
    if data_is_dict:
        data__missing_keys = set(['context']) - data.keys()
        if data__missing_keys:
            raise JsonSchemaValueException("" + (name_prefix or "data") + " must contain " + (str(sorted(data__missing_keys)) + " properties"), value=data, name="" + (name_prefix or "data") + "", definition={'description': 'The refreshed fields evolution@v1 asks for per item. Tags that are no list are ignored by the program.', 'type': 'object', 'required': ['context'], 'properties': {'context': {'type': ['string', 'null']}, 'tags': {}}}, rule='required')
        data_keys = set(data.keys())
        if "context" in data_keys:
            data_keys.remove("context")
            data__context = data["context"]
            if not isinstance(data__context, (str, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".context must be string or null", value=data__context, name="" + (name_prefix or "data") + ".context", definition={'type': ['string', 'null']}, rule='type')
        if "tags" in data_keys:
            data_keys.remove("tags")
            data__tags = data["tags"]
    return data


def extraction_item(data, custom_formats={}, name_prefix=None):
    if not isinstance(data, (dict)):
        raise JsonSchemaValueException("" + (name_prefix or "data") + " must be object", value=data, name="" + (name_prefix or "data") + "", definition={'description': "One memory candidate of extraction@v1. The category allow-list and the confidence cap are the program's (ADR-007 §1b).", 'type': 'object', 'required': ['category', 'context'], 'properties': {'category': {'type': 'string'}, 'context': {'type': 'string'}, 'body': {'type': ['string', 'null']}, 'confidence': {'type': ['number', 'string', 'null']}, 'fromSeq': {'type': ['number', 'string', 'null']}}}, rule='type')
    data_is_dict = isinstance(data, dict)
    if data_is_dict:
        data__missing_keys = set(['category', 'context']) - data.keys()
        if data__missing_keys:
            raise JsonSchemaValueException("" + (name_prefix or "data") + " must contain " + (str(sorted(data__missing_keys)) + " properties"), value=data, name="" + (name_prefix or "data") + "", definition={'description': "One memory candidate of extraction@v1. The category allow-list and the confidence cap are the program's (ADR-007 §1b).", 'type': 'object', 'required': ['category', 'context'], 'properties': {'category': {'type': 'string'}, 'context': {'type': 'string'}, 'body': {'type': ['string', 'null']}, 'confidence': {'type': ['number', 'string', 'null']}, 'fromSeq': {'type': ['number', 'string', 'null']}}}, rule='required')
        data_keys = set(data.keys())
        if "category" in data_keys:
            data_keys.remove("category")
            data__category = data["category"]
            if not isinstance(data__category, (str)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".category must be string", value=data__category, name="" + (name_prefix or "data") + ".category", definition={'type': 'string'}, rule='type')
        if "context" in data_keys:
            data_keys.remove("context")
            data__context = data["context"]
            if not isinstance(data__context, (str)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".context must be string", value=data__context, name="" + (name_prefix or "data") + ".context", definition={'type': 'string'}, rule='type')
        if "body" in data_keys:
            data_keys.remove("body")
            data__body = data["body"]
            if not isinstance(data__body, (str, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".body must be string or null", value=data__body, name="" + (name_prefix or "data") + ".body", definition={'type': ['string', 'null']}, rule='type')
        if "confidence" in data_keys:
            data_keys.remove("confidence")
            data__confidence = data["confidence"]
            if not isinstance(data__confidence, (int, float, Decimal, str, NoneType)) or isinstance(data__confidence, bool):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".confidence must be number or string or null", value=data__confidence, name="" + (name_prefix or "data") + ".confidence", definition={'type': ['number', 'string', 'null']}, rule='type')
        if "fromSeq" in data_keys:
            data_keys.remove("fromSeq")
            data__fromSeq = data["fromSeq"]
            if not isinstance(data__fromSeq, (int, float, Decimal, str, NoneType)) or isinstance(data__fromSeq, bool):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".fromSeq must be number or string or null", value=data__fromSeq, name="" + (name_prefix or "data") + ".fromSeq", definition={'type': ['number', 'string', 'null']}, rule='type')
    return data


def linkgen_link(data, custom_formats={}, name_prefix=None):
    if not isinstance(data, (dict)):
        raise JsonSchemaValueException("" + (name_prefix or "data") + " must be object", value=data, name="" + (name_prefix or "data") + "", definition={'description': "One link linkgen@v1 proposes. The edge vocabulary and the neighbor allow-list are the program's (ADR-007 §4.1).", 'type': 'object', 'required': ['to', 'type'], 'properties': {'to': {'type': 'string'}, 'type': {'type': 'string'}}}, rule='type')
    data_is_dict = isinstance(data, dict)
    if data_is_dict:
        data__missing_keys = set(['to', 'type']) - data.keys()
        if data__missing_keys:
            raise JsonSchemaValueException("" + (name_prefix or "data") + " must contain " + (str(sorted(data__missing_keys)) + " properties"), value=data, name="" + (name_prefix or "data") + "", definition={'description': "One link linkgen@v1 proposes. The edge vocabulary and the neighbor allow-list are the program's (ADR-007 §4.1).", 'type': 'object', 'required': ['to', 'type'], 'properties': {'to': {'type': 'string'}, 'type': {'type': 'string'}}}, rule='required')
        data_keys = set(data.keys())
        if "to" in data_keys:
            data_keys.remove("to")
            data__to = data["to"]
            if not isinstance(data__to, (str)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".to must be string", value=data__to, name="" + (name_prefix or "data") + ".to", definition={'type': 'string'}, rule='type')
        if "type" in data_keys:
            data_keys.remove("type")
            data__type = data["type"]
            if not isinstance(data__type, (str)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".type must be string", value=data__type, name="" + (name_prefix or "data") + ".type", definition={'type': 'string'}, rule='type')
    return data


def memory_verdict(data, custom_formats={}, name_prefix=None):
    if not isinstance(data, (dict)):
        raise JsonSchemaValueException("" + (name_prefix or "data") + " must be object", value=data, name="" + (name_prefix or "data") + "", definition={'description': "The dedup judge's verdict (ADR-007 §2). The program checks the action and that mergedInto is there.", 'type': 'object', 'required': ['action'], 'properties': {'action': {'type': 'string'}, 'mergedInto': {'type': ['string', 'null']}}}, rule='type')
    data_is_dict = isinstance(data, dict)
    if data_is_dict:
        data__missing_keys = set(['action']) - data.keys()
        if data__missing_keys:
            raise JsonSchemaValueException("" + (name_prefix or "data") + " must contain " + (str(sorted(data__missing_keys)) + " properties"), value=data, name="" + (name_prefix or "data") + "", definition={'description': "The dedup judge's verdict (ADR-007 §2). The program checks the action and that mergedInto is there.", 'type': 'object', 'required': ['action'], 'properties': {'action': {'type': 'string'}, 'mergedInto': {'type': ['string', 'null']}}}, rule='required')
        data_keys = set(data.keys())
        if "action" in data_keys:
            data_keys.remove("action")
            data__action = data["action"]
            if not isinstance(data__action, (str)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".action must be string", value=data__action, name="" + (name_prefix or "data") + ".action", definition={'type': 'string'}, rule='type')
        if "mergedInto" in data_keys:
            data_keys.remove("mergedInto")
            data__mergedInto = data["mergedInto"]
            if not isinstance(data__mergedInto, (str, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".mergedInto must be string or null", value=data__mergedInto, name="" + (name_prefix or "data") + ".mergedInto", definition={'type': ['string', 'null']}, rule='type')
    return data


def reflection_verdict(data, custom_formats={}, name_prefix=None):
    if not isinstance(data, (dict)):
        raise JsonSchemaValueException("" + (name_prefix or "data") + " must be object", value=data, name="" + (name_prefix or "data") + "", definition={'description': 'The one object reflection@v1 asks for per cluster. The program checks the ids (ADR-007 §4.2).', 'type': 'object', 'required': ['insight'], 'properties': {'insight': {'type': ['object', 'null'], 'properties': {'context': {'type': ['string', 'null']}, 'body': {'type': ['string', 'null']}}}, 'contradictions': {'type': ['array', 'null'], 'items': {'type': 'object', 'properties': {'a': {'type': ['string', 'null']}, 'b': {'type': ['string', 'null']}}}}}}, rule='type')
    data_is_dict = isinstance(data, dict)
    if data_is_dict:
        data__missing_keys = set(['insight']) - data.keys()
        if data__missing_keys:
            raise JsonSchemaValueException("" + (name_prefix or "data") + " must contain " + (str(sorted(data__missing_keys)) + " properties"), value=data, name="" + (name_prefix or "data") + "", definition={'description': 'The one object reflection@v1 asks for per cluster. The program checks the ids (ADR-007 §4.2).', 'type': 'object', 'required': ['insight'], 'properties': {'insight': {'type': ['object', 'null'], 'properties': {'context': {'type': ['string', 'null']}, 'body': {'type': ['string', 'null']}}}, 'contradictions': {'type': ['array', 'null'], 'items': {'type': 'object', 'properties': {'a': {'type': ['string', 'null']}, 'b': {'type': ['string', 'null']}}}}}}, rule='required')
        data_keys = set(data.keys())
        if "insight" in data_keys:
            data_keys.remove("insight")
            data__insight = data["insight"]
            if not isinstance(data__insight, (dict, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".insight must be object or null", value=data__insight, name="" + (name_prefix or "data") + ".insight", definition={'type': ['object', 'null'], 'properties': {'context': {'type': ['string', 'null']}, 'body': {'type': ['string', 'null']}}}, rule='type')
            data__insight_is_dict = isinstance(data__insight, dict)
            if data__insight_is_dict:
                data__insight_keys = set(data__insight.keys())
                if "context" in data__insight_keys:
                    data__insight_keys.remove("context")
                    data__insight__context = data__insight["context"]
                    if not isinstance(data__insight__context, (str, NoneType)):
                        raise JsonSchemaValueException("" + (name_prefix or "data") + ".insight.context must be string or null", value=data__insight__context, name="" + (name_prefix or "data") + ".insight.context", definition={'type': ['string', 'null']}, rule='type')
                if "body" in data__insight_keys:
                    data__insight_keys.remove("body")
                    data__insight__body = data__insight["body"]
                    if not isinstance(data__insight__body, (str, NoneType)):
                        raise JsonSchemaValueException("" + (name_prefix or "data") + ".insight.body must be string or null", value=data__insight__body, name="" + (name_prefix or "data") + ".insight.body", definition={'type': ['string', 'null']}, rule='type')
        if "contradictions" in data_keys:
            data_keys.remove("contradictions")
            data__contradictions = data["contradictions"]
            if not isinstance(data__contradictions, (list, tuple, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".contradictions must be array or null", value=data__contradictions, name="" + (name_prefix or "data") + ".contradictions", definition={'type': ['array', 'null'], 'items': {'type': 'object', 'properties': {'a': {'type': ['string', 'null']}, 'b': {'type': ['string', 'null']}}}}, rule='type')
            data__contradictions_is_list = isinstance(data__contradictions, (list, tuple))
            if data__contradictions_is_list:
                data__contradictions_len = len(data__contradictions)
                for data__contradictions_x, data__contradictions_item in enumerate(data__contradictions):
                    if not isinstance(data__contradictions_item, (dict)):
                        raise JsonSchemaValueException("" + (name_prefix or "data") + ".contradictions[{data__contradictions_x}]".format(**locals()) + " must be object", value=data__contradictions_item, name="" + (name_prefix or "data") + ".contradictions[{data__contradictions_x}]".format(**locals()) + "", definition={'type': 'object', 'properties': {'a': {'type': ['string', 'null']}, 'b': {'type': ['string', 'null']}}}, rule='type')
                    data__contradictions_item_is_dict = isinstance(data__contradictions_item, dict)
                    if data__contradictions_item_is_dict:
                        data__contradictions_item_keys = set(data__contradictions_item.keys())
                        if "a" in data__contradictions_item_keys:
                            data__contradictions_item_keys.remove("a")
                            data__contradictions_item__a = data__contradictions_item["a"]
                            if not isinstance(data__contradictions_item__a, (str, NoneType)):
                                raise JsonSchemaValueException("" + (name_prefix or "data") + ".contradictions[{data__contradictions_x}].a".format(**locals()) + " must be string or null", value=data__contradictions_item__a, name="" + (name_prefix or "data") + ".contradictions[{data__contradictions_x}].a".format(**locals()) + "", definition={'type': ['string', 'null']}, rule='type')
                        if "b" in data__contradictions_item_keys:
                            data__contradictions_item_keys.remove("b")
                            data__contradictions_item__b = data__contradictions_item["b"]
                            if not isinstance(data__contradictions_item__b, (str, NoneType)):
                                raise JsonSchemaValueException("" + (name_prefix or "data") + ".contradictions[{data__contradictions_x}].b".format(**locals()) + " must be string or null", value=data__contradictions_item__b, name="" + (name_prefix or "data") + ".contradictions[{data__contradictions_x}].b".format(**locals()) + "", definition={'type': ['string', 'null']}, rule='type')
    return data


def research_plan(data, custom_formats={}, name_prefix=None):
    if not isinstance(data, (dict)):
        raise JsonSchemaValueException("" + (name_prefix or "data") + " must be object", value=data, name="" + (name_prefix or "data") + "", definition={'description': 'The follow-up plan of deepResearch@v1.', 'type': 'object', 'required': ['followUps'], 'properties': {'followUps': {'type': 'array'}, 'collectionName': {'type': ['string', 'null']}}}, rule='type')
    data_is_dict = isinstance(data, dict)
    if data_is_dict:
        data__missing_keys = set(['followUps']) - data.keys()
        if data__missing_keys:
            raise JsonSchemaValueException("" + (name_prefix or "data") + " must contain " + (str(sorted(data__missing_keys)) + " properties"), value=data, name="" + (name_prefix or "data") + "", definition={'description': 'The follow-up plan of deepResearch@v1.', 'type': 'object', 'required': ['followUps'], 'properties': {'followUps': {'type': 'array'}, 'collectionName': {'type': ['string', 'null']}}}, rule='required')
        data_keys = set(data.keys())
        if "followUps" in data_keys:
            data_keys.remove("followUps")
            data__followUps = data["followUps"]
            if not isinstance(data__followUps, (list, tuple)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".followUps must be array", value=data__followUps, name="" + (name_prefix or "data") + ".followUps", definition={'type': 'array'}, rule='type')
        if "collectionName" in data_keys:
            data_keys.remove("collectionName")
            data__collectionName = data["collectionName"]
            if not isinstance(data__collectionName, (str, NoneType)):
                raise JsonSchemaValueException("" + (name_prefix or "data") + ".collectionName must be string or null", value=data__collectionName, name="" + (name_prefix or "data") + ".collectionName", definition={'type': ['string', 'null']}, rule='type')
    return data
