# -*- coding: utf-8 -*-
{
    'name': 'B2B Marketing - Logic School Of Management',
    'version': '19.0.1.0.12',
    'category': 'Marketing',
    'summary': 'B2B institutional marketing, visit tracking and lead management for '
               'educational institutions',
    'description': """
B2B Marketing - Logic School Of Management
=============================================
A proprietary module built by Otomater for Logic School Of Management, for
managing B2B Marketing activities with Schools, Colleges, Universities,
Coaching Centres and Training Institutes.

Features
--------
* Institution database with full contact and academic-strength profile
* Visit planning and visit record tracking with GPS check-in/check-out
* Lead collection during institutional visits
* Seminar and event management, with a Book Seminar / Check In / Check Out
  flow mirroring the visit lifecycle, including a mobile portal form with
  multi-select class/course categories
* MOU (Memorandum of Understanding) lifecycle tracking
* Telegram notifications - officers self-connect via a personal deep link,
  no chat IDs entered manually anywhere
* Multi-level security: Marketing Executive / Manager / Head
* OWL dashboard with KPI cards and charts
* Reports: visit, executive performance, lead, seminar, MOU
""",
    'author': 'Otomater',
    'company': 'Logic School Of Management',
    'website': 'https://otomater.com',
    'license': 'OPL-1',
    'depends': ['base', 'mail', 'web'],
    'data': [
        # security
        'security/otm_b2b_marketing_security.xml',
        'security/ir.model.access.csv',
        # data
        'data/otm_b2b_sequence_data.xml',
        'data/otm_b2b_institution_type_data.xml',
        'data/otm_b2b_activity_type_data.xml',
        'data/otm_b2b_masters_data.xml',
        'data/otm_b2b_seminar_category_data.xml',
        'data/otm_b2b_stream_data.xml',
        'data/otm_b2b_telegram_template_data.xml',
        'data/otm_b2b_cron_data.xml',
        'data/otm_b2b_travel_params.xml',
        'data/otm_b2b_vehicle_data.xml',
        # wizard
        'wizard/otm_b2b_assign_manager_wizard_views.xml',
        'wizard/otm_b2b_visit_complete_wizard_views.xml',
        'wizard/otm_b2b_visit_bulk_complete_wizard_views.xml',
        'wizard/otm_b2b_visit_plan_book_wizard_views.xml',
        'wizard/otm_b2b_telegram_settings_wizard_views.xml',
        'wizard/otm_b2b_seminar_book_wizard_views.xml',
        'wizard/otm_b2b_seminar_complete_wizard_views.xml',
        'wizard/otm_b2b_seminar_lead_import_wizard_views.xml',
        # views
        'views/otm_b2b_institution_type_views.xml',
        'views/otm_b2b_activity_type_views.xml',
        'views/otm_b2b_tag_views.xml',
        'views/otm_b2b_masters_views.xml',
        'views/otm_b2b_seminar_category_views.xml',
        'views/otm_b2b_stream_views.xml',
        'views/otm_b2b_telegram_template_views.xml',
        'views/otm_b2b_institution_views.xml',
        'views/otm_b2b_visit_plan_views.xml',
        'views/otm_b2b_visit_record_views.xml',
        'views/otm_b2b_lead_views.xml',
        'views/otm_b2b_seminar_plan_views.xml',
        'views/otm_b2b_seminar_views.xml',
        'views/otm_b2b_mou_views.xml',
        'views/otm_b2b_dashboard_views.xml',
        'views/otm_b2b_report_views.xml',
        'views/otm_b2b_portal_templates.xml',
        'views/otm_b2b_res_users_views.xml',
        'views/otm_b2b_day_trip_views.xml',
        'views/otm_b2b_km_wallet_views.xml',
        # reports (QWeb)
        'report/otm_b2b_visit_report_templates.xml',
        'report/otm_b2b_mou_report_templates.xml',
        'report/otm_b2b_report_actions.xml',
        # menus (last: needs every action id above to already exist)
        'views/otm_b2b_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'otm_b2b_marketing/static/src/js/otm_b2b_dashboard.js',
            'otm_b2b_marketing/static/src/xml/otm_b2b_dashboard.xml',
            'otm_b2b_marketing/static/src/css/otm_b2b_dashboard.css',
            'otm_b2b_marketing/static/src/js/otm_b2b_km_dashboard.js',
            'otm_b2b_marketing/static/src/xml/otm_b2b_km_dashboard.xml',
            'otm_b2b_marketing/static/src/css/otm_b2b_km_dashboard.css',
            'otm_b2b_marketing/static/src/js/otm_b2b_column_search.js',
            'otm_b2b_marketing/static/src/xml/otm_b2b_column_search.xml',
            'otm_b2b_marketing/static/src/css/otm_b2b_column_search.css',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
    'post_init_hook': 'post_init_hook',
}
