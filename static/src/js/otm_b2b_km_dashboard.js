/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, onMounted, onWillUnmount, useState } from "@odoo/owl";

const PERIODS = [
    { key: "today", label: "Today" },
    { key: "week", label: "This Week" },
    { key: "month", label: "This Month" },
    { key: "last_month", label: "Last Month" },
    { key: "custom", label: "Custom" },
];
const PALETTE = ["#4f46e5", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6"];

export class OtmB2bKmDashboard extends Component {
    static template = "otm_b2b_marketing.KmDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.periods = PERIODS;
        this.state = useState({
            loading: true,
            period: "month",
            dateFrom: "",
            dateTo: "",
            userId: false,
            userName: "",
            data: null,
        });
        onWillStart(() => this.load());
        onMounted(() => {
            // quiet refresh every 60s so new app submissions show up without F5
            this._timer = setInterval(() => this.load(true), 60000);
        });
        onWillUnmount(() => clearInterval(this._timer));
    }

    async load(silent = false) {
        if (!silent) this.state.loading = true;
        try {
            this.state.data = await this.orm.call("otm.b2b.day.trip", "get_km_dashboard", [], {
                period: this.state.period,
                date_from: this.state.dateFrom || false,
                date_to: this.state.dateTo || false,
                user_id: this.state.userId || false,
            });
        } finally {
            this.state.loading = false;
        }
    }

    setPeriod(key) {
        this.state.period = key;
        if (key !== "custom") this.load();
    }
    applyCustom() {
        if (this.state.dateFrom && this.state.dateTo) this.load();
    }
    pickUser(row) {
        if (!this.state.data.is_manager) return;
        this.state.userId = row.id;
        this.state.userName = row.name;
        this.load();
    }
    clearUser() {
        this.state.userId = false;
        this.state.userName = "";
        this.load();
    }

    get maxSeries() {
        return Math.max(1, ...this.state.data.series.map((s) => s.km));
    }
    barHeight(km) {
        return Math.max(km ? 3 : 0, Math.round((km / this.maxSeries) * 100));
    }
    get maxExec() {
        return Math.max(1, ...this.state.data.executives.map((e) => e.km));
    }
    execWidth(km) {
        return Math.round((km / this.maxExec) * 100);
    }
    get showEvery() {
        return Math.ceil(this.state.data.series.length / 12);
    }
    get donutStyle() {
        const v = this.state.data.vehicles;
        const total = v.reduce((a, b) => a + b.km, 0);
        if (!total) return "background:#e5e7eb";
        let acc = 0;
        const parts = v.map((x, i) => {
            const from = acc;
            acc += (x.km / total) * 100;
            return `${PALETTE[i % PALETTE.length]} ${from}% ${acc}%`;
        });
        return `background:conic-gradient(${parts.join(",")})`;
    }
    color(i) {
        return PALETTE[i % PALETTE.length];
    }
    money(v) {
        return `${this.state.data.currency}${(v || 0).toLocaleString("en-IN", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        })}`;
    }
    num(v) {
        return (v || 0).toLocaleString("en-IN", { maximumFractionDigits: 1 });
    }
    deltaClass(d) {
        if (d === null || d === undefined) return "text-muted";
        return d >= 0 ? "km_up" : "km_down";
    }
    deltaText(d) {
        if (d === null || d === undefined) return "no previous data";
        return `${d >= 0 ? "▲" : "▼"} ${Math.abs(d)}% vs previous period`;
    }
    stateLabel(s) {
        return { in_progress: "On Trip", completed: "Completed", approved: "Approved" }[s] || s;
    }

    openTrips(extra = []) {
        const d = this.state.data;
        const domain = [
            ["trip_date", ">=", d.date_from],
            ["trip_date", "<=", d.date_to],
            ...extra,
        ];
        if (this.state.userId) domain.push(["user_id", "=", this.state.userId]);
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Day Trips (KM)",
            res_model: "otm.b2b.day.trip",
            views: [[false, "list"], [false, "form"]],
            domain,
        });
    }
    openTrip(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "otm.b2b.day.trip",
            res_id: id,
            views: [[false, "form"]],
        });
    }
    openWallet() {
        this.action.doAction("otm_b2b_marketing.action_otm_b2b_km_wallet_txn");
    }
}

registry.category("actions").add("otm_b2b_km_dashboard", OtmB2bKmDashboard);
