/* B2B Day Trip - offline queue for college check-out / stop / return-home KM.
 * Every submission gets a client UUID + the ORIGINAL event time and is stored
 * in IndexedDB BEFORE any network call. An entry leaves the queue only when
 * the server confirms it ('saved' or 'duplicate'). Rejected entries stay,
 * marked "needs attention"; only an explicit user Discard removes them. */
(function () {
    'use strict';
    var body = document.body;
    var TRIP = body.getAttribute('data-trip-id');
    var URL_SYNC = body.getAttribute('data-sync-url');
    var OFFLINE_ON = body.getAttribute('data-offline') === '1';
    var DB_NAME = 'otm_b2b_trip', STORE = 'queue';
    var banner = document.getElementById('otm_sync_banner');
    var listEl = document.getElementById('otm_sync_list');
    var msgEl = document.getElementById('otm_sync_msg');
    var busy = false;

    function uuid() {
        if (window.crypto && crypto.randomUUID) { return crypto.randomUUID(); }
        var a = new Uint8Array(16); (window.crypto || window.msCrypto).getRandomValues(a);
        return Array.prototype.map.call(a, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
    }
    function say(text, kind) {
        msgEl.textContent = text || '';
        msgEl.className = 'otm_msg ' + (kind || '');
        msgEl.style.display = text ? 'block' : 'none';
    }
    function openDb() {
        return new Promise(function (res, rej) {
            if (!window.indexedDB) { return rej(new Error('no indexedDB')); }
            var r = indexedDB.open(DB_NAME, 1);
            r.onupgradeneeded = function () { r.result.createObjectStore(STORE, {keyPath: 'uuid'}); };
            r.onsuccess = function () { res(r.result); };
            r.onerror = function () { rej(r.error || new Error('db open failed')); };
        });
    }
    function tx(mode, fn) {
        return openDb().then(function (db) {
            return new Promise(function (res, rej) {
                var t = db.transaction(STORE, mode), s = t.objectStore(STORE), out = fn(s);
                t.oncomplete = function () { res(out && out.result !== undefined ? out.result : undefined); };
                t.onerror = t.onabort = function () { rej(t.error || new Error('db tx failed')); };
            });
        });
    }
    function put(item) { return tx('readwrite', function (s) { return s.put(item); }); }
    function del(id) { return tx('readwrite', function (s) { return s.delete(id); }); }
    function all() {
        return tx('readonly', function (s) { return s.getAll(); }).then(function (rows) {
            return (rows || []).filter(function (r) { return r.trip === TRIP; })
                .sort(function (a, b) { return a.created < b.created ? -1 : 1; });
        });
    }

    function render() {
        return all().then(function (rows) {
            var pend = rows.length;
            banner.className = 'otm_banner ' + (navigator.onLine ? 'on' : 'off');
            banner.querySelector('.otm_state').textContent =
                (navigator.onLine ? 'Online' : 'Offline') + (pend ? ' - ' + pend + ' pending sync' : '');
            banner.querySelector('.otm_sync_btn').style.display = pend ? 'inline-block' : 'none';
            listEl.innerHTML = '';
            rows.forEach(function (r) {
                var li = document.createElement('div');
                li.className = 'otm_q ' + (r.status === 'failed' ? 'failed' : '');
                var t = r.action + ' - ' + (r.payload.label || '') + ' (' + r.payload.event_time.slice(11, 16) + ' UTC)';
                li.appendChild(document.createTextNode(t + (r.status === 'failed' ? ' - NEEDS ATTENTION: ' + r.error : ' - waiting to sync')));
                if (r.status === 'failed') {
                    var b = document.createElement('a'); b.href = '#'; b.textContent = ' Discard';
                    b.onclick = function (e) {
                        e.preventDefault();
                        if (confirm('Discard this entry? It was NOT saved on the server.')) { del(r.uuid).then(render); }
                    };
                    li.appendChild(b);
                }
                listEl.appendChild(li);
            });
            return rows;
        }).catch(function () {
            banner.className = 'otm_banner off';
            banner.querySelector('.otm_state').textContent = 'Local storage unavailable';
        });
    }

    function send(item) {
        return fetch(URL_SYNC, {method: 'POST', headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify(item.payload), credentials: 'same-origin'})
            .then(function (r) { return r.json(); });
    }

    function syncNow(silent) {
        if (busy || !navigator.onLine) { return Promise.resolve(); }
        busy = true;
        return all().then(function (rows) {
            var chain = Promise.resolve(), synced = 0, stop = false;
            rows.filter(function (r) { return r.status !== 'failed'; }).forEach(function (item) {
                chain = chain.then(function () {
                    if (stop) { return; }
                    return send(item).then(function (resp) {
                        if (resp.ok) { synced++; return del(item.uuid); }
                        item.status = 'failed'; item.error = resp.message || 'Rejected by server';
                        return put(item);
                    }).catch(function () { stop = true; });  /* network down: keep, retry later */
                });
            });
            return chain.then(function () { return synced; });
        }).then(function (n) {
            busy = false;
            return render().then(function (rows) {
                if (n) { say(n + ' entr' + (n > 1 ? 'ies' : 'y') + ' synced to the server.', 'ok'); }
                if (n && !(rows || []).length) { setTimeout(function () { location.reload(); }, 1200); }
            });
        }).catch(function () { busy = false; });
    }

    function getGps() {
        return new Promise(function (res) {
            if (!navigator.geolocation) { return res({}); }
            navigator.geolocation.getCurrentPosition(function (p) {
                res({latitude: p.coords.latitude, longitude: p.coords.longitude, accuracy: p.coords.accuracy});
            }, function () { res({}); }, {enableHighAccuracy: true, timeout: 8000, maximumAge: 30000});
        });
    }

    function onSubmit(ev) {
        var form = ev.target, action = form.getAttribute('data-otm-action');
        if (!action) { return; }
        ev.preventDefault();
        var btn = form.querySelector('button[type=submit]');
        if (btn) { btn.disabled = true; }
        var payload = {action: action, client_uuid: uuid(), event_time: new Date().toISOString()};
        Array.prototype.forEach.call(form.elements, function (el) {
            if (!el.name || el.name === 'csrf_token') { return; }
            if ((el.type === 'radio' || el.type === 'checkbox') && !el.checked) { return; }
            payload[el.name] = el.value;
        });
        var sel = form.querySelector('select[name=visit_plan_id]');
        payload.label = (sel && sel.selectedIndex >= 0 && sel.value) ? sel.options[sel.selectedIndex].text
            : (payload.location_name || '');
        getGps().then(function (gps) {
            Object.keys(gps).forEach(function (k) { payload[k] = gps[k]; });
            var item = {uuid: payload.client_uuid, trip: TRIP, action: action, payload: payload,
                        created: payload.event_time, status: 'pending'};
            var stored = OFFLINE_ON ? put(item) : Promise.resolve();
            return stored.then(function () {
                if (!navigator.onLine && !OFFLINE_ON) {
                    say('No internet. Offline queue is disabled, so NOTHING was saved. Try again when online.', 'err');
                    return;
                }
                if (!navigator.onLine) {
                    say('Saved on this phone only - NOT yet on the server. It will sync automatically when internet returns.', 'warn');
                    form.reset(); return render();
                }
                return send(item).then(function (resp) {
                    if (resp.ok) {
                        return (OFFLINE_ON ? del(item.uuid) : Promise.resolve()).then(function () {
                            say(resp.message || 'Saved on the server.', resp.km_error ? 'warn' : 'ok');
                            setTimeout(function () { location.reload(); }, resp.km_error ? 3500 : 900);
                        });
                    }
                    if (OFFLINE_ON) { item.status = 'failed'; item.error = resp.message || 'Rejected'; put(item); }
                    say(resp.message || 'Rejected by the server.', 'err');
                    return render();
                }).catch(function () {
                    if (OFFLINE_ON) {
                        say('Server not reachable. Saved on this phone only - NOT yet on the server; will retry automatically.', 'warn');
                        form.reset(); return render();
                    }
                    say('Server not reachable. Nothing was saved. Try again.', 'err');
                });
            }, function () {
                say('Could not save on this phone (storage blocked/full). NOTHING was saved - please try again or note the reading.', 'err');
            });
        }).then(function () { if (btn) { btn.disabled = false; } });
    }

    document.addEventListener('submit', onSubmit, true);
    window.addEventListener('online', function () { render(); syncNow(); });
    window.addEventListener('offline', render);
    banner.querySelector('.otm_sync_btn').addEventListener('click', function (e) { e.preventDefault(); syncNow(); });
    render().then(function () { syncNow(); });
    setInterval(function () { syncNow(); }, 30000);
})();
