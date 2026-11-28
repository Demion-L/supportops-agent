"""Characterization of the SupportOps domain models (HERMES-E2P02-05, preparation).

Pins the externally visible shape of the domain entities and enums *before* ``models.py`` is
split into domain and trace parts. The split must keep these schemas, enum values and the
import path ``supportops_agent.models`` unchanged (expectations are not to be edited; only the
import location may be, deliberately, together with the capability extraction).
"""

import pytest

from supportops_agent import models

DOMAIN_SCHEMAS = {'OrderRecord': {'$defs': {'OrderStatus': {'description': 'Supported order lifecycle states.',
                                           'enum': ['paid',
                                                    'shipped',
                                                    'delivered',
                                                    'cancelled',
                                                    'refunded'],
                                           'title': 'OrderStatus',
                                           'type': 'string'}},
                 'additionalProperties': False,
                 'description': 'Order information returned by an order lookup tool.',
                 'properties': {'amount_cents': {'exclusiveMinimum': 0,
                                                 'title': 'Amount Cents',
                                                 'type': 'integer'},
                                'created_at': {'format': 'date',
                                               'title': 'Created At',
                                               'type': 'string'},
                                'currency': {'pattern': '^[A-Z]{3}$',
                                             'title': 'Currency',
                                             'type': 'string'},
                                'customer_id': {'maxLength': 100,
                                                'minLength': 1,
                                                'title': 'Customer Id',
                                                'type': 'string'},
                                'delivered_at': {'anyOf': [{'format': 'date', 'type': 'string'},
                                                           {'type': 'null'}],
                                                 'default': None,
                                                 'title': 'Delivered At'},
                                'order_id': {'maxLength': 100,
                                             'minLength': 1,
                                             'title': 'Order Id',
                                             'type': 'string'},
                                'status': {'$ref': '#/$defs/OrderStatus'}},
                 'required': ['order_id',
                              'customer_id',
                              'status',
                              'amount_cents',
                              'currency',
                              'created_at'],
                 'title': 'OrderRecord',
                 'type': 'object'},
 'SupportCase': {'$defs': {'CasePriority': {'description': 'Supported priorities of an internal '
                                                           'support case.',
                                            'enum': ['low', 'normal', 'high', 'urgent'],
                                            'title': 'CasePriority',
                                            'type': 'string'}},
                 'description': 'Internal support case created from a ticket.',
                 'properties': {'case_id': {'title': 'Case Id', 'type': 'string'},
                                'priority': {'$ref': '#/$defs/CasePriority'},
                                'reason': {'title': 'Reason', 'type': 'string'},
                                'status': {'default': 'open', 'title': 'Status', 'type': 'string'},
                                'ticket_id': {'title': 'Ticket Id', 'type': 'string'}},
                 'required': ['case_id', 'ticket_id', 'reason', 'priority'],
                 'title': 'SupportCase',
                 'type': 'object'},
 'SupportTicket': {'additionalProperties': False,
                   'description': 'Incoming customer support request.',
                   'properties': {'customer_id': {'maxLength': 100,
                                                  'minLength': 1,
                                                  'title': 'Customer Id',
                                                  'type': 'string'},
                                  'message': {'maxLength': 4000,
                                              'minLength': 1,
                                              'title': 'Message',
                                              'type': 'string'},
                                  'order_id': {'anyOf': [{'type': 'string'}, {'type': 'null'}],
                                               'default': None,
                                               'title': 'Order Id'},
                                  'ticket_id': {'maxLength': 100,
                                                'minLength': 1,
                                                'title': 'Ticket Id',
                                                'type': 'string'}},
                   'required': ['ticket_id', 'customer_id', 'message'],
                   'title': 'SupportTicket',
                   'type': 'object'}}

ENUM_VALUES = {'AgentRunStatus': ['running', 'completed', 'failed'],
 'AgentStepType': ['classification',
                   'policy_decision',
                   'llm_call',
                   'tool_execution',
                   'final',
                   'failure'],
 'CasePriority': ['low', 'normal', 'high', 'urgent'],
 'OrderStatus': ['paid', 'shipped', 'delivered', 'cancelled', 'refunded']}


@pytest.mark.parametrize("name", sorted(DOMAIN_SCHEMAS))
def test_domain_model_json_schema_is_stable(name):
    assert getattr(models, name).model_json_schema() == DOMAIN_SCHEMAS[name]


@pytest.mark.parametrize("name", sorted(ENUM_VALUES))
def test_enum_values_are_stable(name):
    assert [e.value for e in getattr(models, name)] == ENUM_VALUES[name]


@pytest.mark.parametrize("name", ["SupportTicket", "OrderRecord"])
def test_domain_models_forbid_extra_fields(name):
    assert getattr(models, name).model_config["extra"] == "forbid"


def test_support_ticket_strips_whitespace_and_defaults_order_id():
    ticket = models.SupportTicket(ticket_id=" T-1 ", customer_id=" C-1 ", message="  hi  ")
    assert (ticket.ticket_id, ticket.customer_id, ticket.message, ticket.order_id) == (
        "T-1", "C-1", "hi", None,
    )


def test_support_case_defaults_to_open():
    case = models.SupportCase(
        case_id="c", ticket_id="t", reason="r", priority=models.CasePriority.HIGH
    )
    assert case.status == "open"
