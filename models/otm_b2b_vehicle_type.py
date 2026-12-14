# -*- coding: utf-8 -*-
from odoo import fields, models


class OtmB2bVehicleType(models.Model):
    """Vehicle the executive travels in (Bike, Car...). Each has its own
    amount per km; the trip copies it when it starts."""
    _name = 'otm.b2b.vehicle.type'
    _description = 'B2B Travel Vehicle Type'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    rate_per_km = fields.Float(
        string='Amount per KM', digits=(16, 2),
        help='Used for trips taken in this vehicle. 0 = use the general rate from Travel Settings.')

    _sql_constraints = [('name_uniq', 'unique(name)', 'This vehicle type already exists.')]
