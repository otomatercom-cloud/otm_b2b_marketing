# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api

PARAMS = (
    'otm_b2b_marketing.enable_checkout_km_entry',
    'otm_b2b_marketing.allow_manual_km',
    'otm_b2b_marketing.enable_offline_km_queue',
)


def migrate(cr, version):
    """KM workflow switches: default ON (previous behaviour) for existing DBs.
    Historic trips/stops are untouched: new audit columns get their defaults
    (source = backend) and old stops simply have no GPS / uuid."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    icp = env['ir.config_parameter'].sudo()
    for key in PARAMS:
        if not icp.get_param(key):
            icp.set_param(key, 'True')
