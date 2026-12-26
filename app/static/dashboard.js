const el = id => document.getElementById(id);
const fmt = (n, d = 2) => Number(n || 0).toFixed(d);

function rows(id, values) {
    const root = el(id);
    root.replaceChildren();
    for (const row of values) {
        const tr = document.createElement('tr');
        for (const value of row) {
            const td = document.createElement('td');
            td.textContent = String(value ?? '—');
            tr.append(td)
        }
        root.append(tr)
    }
}

function metric(name, value) {
    const div = document.createElement('div');
    div.className = 'metric';
    const label = document.createElement('span');
    label.className = 'muted';
    label.textContent = name;
    const strong = document.createElement('strong');
    strong.textContent = value;
    div.append(label, strong);
    el('metrics').append(div)
}
async function api(path, options) {
    const r = await fetch(path, options);
    const data = await r.json();
    if (!r.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Request failed: ' + r.status);
    return data
}
api('/health').then(d => el('health').textContent = 'Gateway ' + d.status + ' · ' + d.configured_providers + ' configured providers').catch(e => el('health').textContent = e.message);
el('refresh').onclick = async () => {
    el('refresh').disabled = true;
    el('metrics').replaceChildren();
    rows('teams', []);
    rows('traces', []);
    try {
        const d = await api('/api/metrics', {
            headers: {
                'X-Admin-Key': el('admin').value
            }
        });
        const t = Object.entries(d.teams);
        metric('Requests', t.reduce((a, [k, v]) => a + v.requests, 0));
        metric('Estimated spend', '₹' + fmt(t.reduce((a, [k, v]) => a + v.spend_inr, 0)));
        metric('Teams with traces', t.length);
        metric('Dropped traces', d.dropped_traces);
        rows('teams', t.map(([k, v]) => [k, v.requests, fmt(v.p50_ms), fmt(v.p95_ms), fmt(v.error_rate * 100), fmt(v.cache_hit_rate * 100), fmt(v.spend_inr, 4)]));
        rows('traces', d.recent_traces.slice().reverse().map(v => [v.id, v.provider, v.route, v.tokens, fmt(v.inr, 4), v.latency_ms, v.cache_hit, v.fallback, v.error]));
        el('status').textContent = t.length ? 'Metrics loaded.' : 'No recorded traces yet.'
    } catch (e) {
        el('status').textContent = e.message
    } finally {
        el('refresh').disabled = false
    }
};
el('run').onclick = async () => {
    el('run').disabled = true;
    el('answer').textContent = 'Running…';
    try {
        const d = await api('/api/refund', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                Authorization: 'Bearer ' + el('key').value
            },
            body: JSON.stringify({
                question: el('question').value
            })
        });
        el('answer').textContent = d.answer ?? 'No answer returned'
    } catch (e) {
        el('answer').textContent = e.message
    } finally {
        el('run').disabled = false
    }
};

async function versions() {
    const root = el('versions'),
        headers = {
            'X-Admin-Key': el('admin').value
        };
    root.textContent = 'Loading…';
    try {
        const data = await api('/api/prompts/refund', {
            headers
        });
        root.replaceChildren();
        for (const item of data.versions) {
            const line = document.createElement('p'),
                button = document.createElement('button');
            line.textContent = 'v' + item.version + ' · ' + item.template + ' ';
            button.textContent = item.active ? 'Active' : 'Activate';
            button.disabled = !!item.active;
            button.onclick = async () => {
                try {
                    await api('/api/prompts/refund/' + item.version + '/promote', {
                        method: 'POST',
                        headers
                    });
                    await versions()
                } catch (e) {
                    root.textContent = e.message
                }
            };
            line.append(button);
            root.append(line);
        }
    } catch (e) {
        root.textContent = e.message
    }
}
el('loadVersions').onclick = versions;
