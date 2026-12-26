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
    let r;
    try {
        r = await fetch(path, { ...options, mode: 'same-origin', redirect: 'error', cache: 'no-store' });
    } catch {
        throw Error('Connection failed. Check the health link and your network before retrying.');
    }
    if (!r.headers.get('content-type')?.includes('application/json')) {
        throw Error('Unexpected response (HTTP ' + r.status + '). Check gateway health.');
    }
    const data = await r.json();
    if (!r.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Request failed: ' + r.status);
    return data
}
el('createTeam').onclick = async () => {
    const status = el('teamStatus');
    const admin = el('admin').value.trim();
    if (!admin) return status.textContent = 'Enter the admin key in Observability first.';
    if (el('key').value) return status.textContent = 'Clear the existing team key before creating a new one.';
    el('createTeam').disabled = true;
    status.textContent = 'Creating team…';
    try {
        const team = await api('/api/teams', {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-Admin-Key': admin},
            body: JSON.stringify({rpm: 10, budget_inr: 5, token_budget: 10000})
        });
        el('key').value = team.api_key;
        status.textContent = 'Demo team created. Its key is filled in above.';
    } catch (e) {
        status.textContent = e.message;
    } finally {
        el('createTeam').disabled = false;
    }
};

el('checkProviders').onclick = async () => {
    const status = el('providerStatus');
    const key = el('key').value.trim();
    if (!key) return status.textContent = 'Enter a team key first.';
    el('checkProviders').disabled = true;
    const results = [];
    try {
        for (const provider of ['groq', 'gemini']) {
            status.textContent = [...results, 'Checking ' + provider + '…'].join(' · ');
            try {
                const result = await api('/v1/chat/completions', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + key},
                    body: JSON.stringify({
                        model: provider, tomato_eval_provider: provider, max_tokens: 256,
                        messages: [{role: 'user', content: 'Reply with the word hello.'}]
                    })
                });
                const answer = result.choices?.[0]?.message?.content;
                results.push(provider + (typeof answer === 'string' && answer.trim() ? ' responded' : ' returned no text'));
            } catch (e) {
                results.push(provider + ' failed — ' + e.message);
            }
        }
        status.textContent = results.join(' · ');
    } finally {
        el('checkProviders').disabled = false;
    }
};

el('refresh').onclick = async () => {
    el('refresh').disabled = true;
    el('metrics').replaceChildren();
    rows('teams', []);
    rows('traces', []);
    rows('experiments', []);
    rows('shadows', []);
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
        rows('experiments', Object.entries(d.experiments || {}).map(([k, v]) => [k, v.requests, v.errors, v.fallbacks, fmt(v.mean_ms), fmt(v.estimated_inr, 4)]));
        rows('shadows', (d.shadow?.comparisons || []).map(v => [v.primary, v.candidate, v.status, fmt(v.primary_ms), fmt(v.candidate_ms), v.text_similarity ?? '—', fmt(v.primary_inr, 4), v.candidate_inr == null ? '—' : fmt(v.candidate_inr, 4)]));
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

const adminHeaders = () => ({'X-Admin-Key': el('admin').value.trim(), 'Content-Type': 'application/json'});
let teamList = [];
function fillTeam() {
    const t = teamList.find(v => v.id === el('teamSelect').value);
    const values = t || {rpm: 10, budget_inr: 5, token_budget: 10000, policy: 'cheapest', ttl: 300, threshold: 0.96, blocked_topics: []};
    for (const [id, field] of Object.entries({teamRpm:'rpm',teamBudget:'budget_inr',teamTokens:'token_budget',teamPolicy:'policy',teamTtl:'ttl',teamThreshold:'threshold',teamAB:'ab_gemini_percent'})) {
        el(id).value = values[field] ?? '';
    }
    el('teamTopics').value = values.blocked_topics.join(', ');
    el('rotateTeam').disabled = !t;
}
async function loadTeams(selected = '') {
    const data = await api('/api/teams', {headers: adminHeaders()});
    teamList = data.teams;
    const root = el('teamSelect');
    root.replaceChildren(new Option('New team', ''));
    for (const t of teamList) root.append(new Option(t.id + ' · ₹' + fmt(t.spent) + ' used', t.id));
    root.value = selected;
    fillTeam();
}
el('teamSelect').onchange = fillTeam;
el('loadTeams').onclick = async () => {
    try {
        await loadTeams();
        el('adminTeamStatus').textContent = 'Teams loaded.';
    } catch (e) { el('adminTeamStatus').textContent = e.message; }
};
el('saveTeam').onclick = async () => {
    const status = el('adminTeamStatus');
    const id = el('teamSelect').value;
    if (!id && el('key').value) return status.textContent = 'Clear the current team key before creating another team.';
    const fields = ['teamRpm','teamBudget','teamTokens','teamTtl','teamThreshold'];
    if (fields.some(id => !el(id).value || !el(id).checkValidity()) || !el('teamAB').checkValidity()) return status.textContent = 'Check the numeric limits.';
    const data = {rpm:Number(el('teamRpm').value),budget_inr:Number(el('teamBudget').value),token_budget:Number(el('teamTokens').value),policy:el('teamPolicy').value,ttl:Number(el('teamTtl').value),threshold:Number(el('teamThreshold').value),blocked_topics:el('teamTopics').value.split(',').map(x=>x.trim()).filter(Boolean),ab_gemini_percent:el('teamAB').value === '' ? null : Number(el('teamAB').value)};
    el('saveTeam').disabled = true;
    try {
        const t = await api(id ? '/api/teams/' + encodeURIComponent(id) : '/api/teams', {method:id?'PATCH':'POST',headers:adminHeaders(),body:JSON.stringify(data)});
        if (t.api_key) el('key').value = t.api_key;
        await loadTeams(id || t.team_id);
        status.textContent = id ? 'Team settings saved.' : 'Team created. Save its key privately from Provider checks.';
    } catch (e) { status.textContent = e.message; }
    finally { el('saveTeam').disabled = false; }
};
el('rotateTeam').onclick = async () => {
    const id = el('teamSelect').value;
    if (!id || !confirm('Rotate this team key? The previous key will stop working.')) return;
    el('rotateTeam').disabled = true;
    try {
        const t = await api('/api/teams/' + encodeURIComponent(id) + '/rotate', {method:'POST',headers:adminHeaders()});
        el('key').value = t.api_key;
        el('adminTeamStatus').textContent = 'Replacement key is in Provider checks. Save privately.';
    } catch (e) { el('adminTeamStatus').textContent = e.message; }
    finally { el('rotateTeam').disabled = false; }
};
el('shadowRun').onclick = async () => {
    const status = el('shadowStatus');
    if (!el('key').value.trim()) return status.textContent = 'Enter a team key in Provider checks.';
    el('shadowRun').disabled = true;
    try {
        const data = await api('/v1/chat/completions',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+el('key').value.trim(),'X-Tomato-Shadow':'true'},body:JSON.stringify({model:'auto',temperature:0,max_tokens:256,messages:[{role:'user',content:'Public FAQ: Explain why delivery fees may vary.'}]})});
        status.textContent = 'Primary returned. Refresh metrics after a few seconds to see whether the comparison completed. ' + (data.choices?.[0]?.message?.content || '');
    } catch (e) { status.textContent = e.message; }
    finally { el('shadowRun').disabled = false; }
};
