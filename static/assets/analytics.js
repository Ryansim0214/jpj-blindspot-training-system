// All charts use local DOM/SVG. Percentages from the API are already in percentage points.
function percentLabel(value) {
  return Number.isFinite(value) ? Math.max(0, Math.min(100, value)).toFixed(1) + '%' : 'Awaiting first mock';
}
function renderAnalytics(result) {
  const host = $('#compliance-chart');
  const sessions = result.trend.filter(row => row.checks > 0);
  if (host && !sessions.length) host.textContent = 'Complete your first scored session to view the trend chart.';
  else if (host) {
    const x = i => sessions.length === 1 ? 155 : 35 + 236*i/(sessions.length-1);
    const y = n => 116 - n;
    const points = sessions.map((r,i)=>x(i)+','+y(r.compliance)).join(' ');
    const dots = sessions.map((r,i)=>`<circle cx="${x(i)}" cy="${y(r.compliance)}" r="3" fill="#087e75"><title>Session #${r.session_id}: ${r.compliance}%</title></circle>`).join('');
    host.innerHTML = `<svg viewBox="0 0 310 145" role="img" aria-label="Blind-spot compliance, oldest to newest"><text x="0" y="16" font-size="11">100%</text><text x="9" y="118" font-size="11">0%</text><polygon points="${x(0)},116 ${points} ${x(sessions.length-1)},116" fill="#cfebe2"/><path d="M35 26H271" stroke="#74877d" stroke-dasharray="4 3"/><text x="275" y="29" font-size="10">90%</text><polyline points="${points}" fill="none" stroke="#087e75" stroke-width="2"/>${dots}<text x="35" y="139" font-size="12">Session #${sessions[0].session_id}</text>${sessions.length>1?'<text x="271" y="139" text-anchor="end" font-size="12">#'+sessions.at(-1).session_id+'</text>':''}</svg>`;
  }
  const learning = result.theory;
  setHtml('#theory-chart', (learning.attempts?'':'<p>Complete your first quiz to see category accuracy.</p>') +
    Object.entries(learning.categories).map(([key,row])=>`<div><strong>${esc(key)}</strong><div>${row.total?percentLabel(row.accuracy):'No answers'} · ${row.mistakes} mistakes${key===learning.weakest_category?' · Most mistakes':''}</div><div class="category-bar ${key===learning.weakest_category?'weak':''}"><i style="width:${row.accuracy||0}%"></i></div></div>`).join(''));
  const provisional=result.provisional_score!=null, hasTheory=result.theory_score_avg!=null;
  const pw = (hasTheory || provisional) ? 0.8 : 1;
  const practical=pw*(provisional?result.practice_component:result.practical_score);
  const theory=(1-pw)*(result.theory_score_avg||0);
  const gate=result.booking_gate;
  setHtml('#score-chart', `<svg viewBox="0 0 300 78" role="img" aria-label="Practical and theory contributions toward the booking gate"><rect x="10" y="16" width="280" height="22" rx="4" fill="#e5ece8"/><rect x="10" y="16" width="${2.8*practical}" height="22" fill="#087e75"/><rect x="${10+2.8*practical}" y="16" width="${2.8*theory}" height="22" fill="#79baa5"/><path d="M${10+2.8*gate} 9v38" stroke="#344b41" stroke-width="2"/><text x="${10+2.8*gate}" y="64" text-anchor="end" font-size="13">Gate ${gate}%</text></svg><p>Practical · ${practical.toFixed(1)} points (${100*pw}% weight)<br>Theory · ${theory.toFixed(1)} points (${Math.round(100*(1-pw))}% weight)</p>${!hasTheory&&!provisional?'<small>After the first mock, the split is 80% practical and 20% theory.</small>':''}${result.mandatory_failure?'<p>Mandatory failure holds official readiness at zero.</p>':''}`);
}
