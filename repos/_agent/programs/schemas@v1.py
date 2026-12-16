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
