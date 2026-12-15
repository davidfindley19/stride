// ── iOS 27 palette (theme-aware; charts read this at draw time) ─────────────
const _dark=()=>{const t=document.documentElement.getAttribute('data-theme');return t?t==='dark':matchMedia('(prefers-color-scheme: dark)').matches};
const P={
  get grid(){return _dark()?'rgba(84,84,88,.45)':'rgba(60,60,67,.12)'},
  get tick(){return _dark()?'#98989F':'#6C6C70'},
  get tipBg(){return _dark()?'#2C2C2E':'#FFFFFF'},
  get tipBorder(){return _dark()?'rgba(84,84,88,.6)':'rgba(60,60,67,.18)'},
  get tipTitle(){return _dark()?'#98989F':'#6C6C70'},
  get tipBody(){return _dark()?'#FFFFFF':'#000000'},
  get track(){return _dark()?'#3A3A3C':'#E5E5EA'},
  get blue(){return _dark()?'#0A84FF':'#007AFF'},
  get green(){return _dark()?'#30D158':'#34C759'},
  get orange(){return _dark()?'#FF9F0A':'#FF9500'},
  get yellow(){return _dark()?'#FFD60A':'#FFCC00'},
  get red(){return _dark()?'#FF453A':'#FF3B30'},
  get purple(){return _dark()?'#BF5AF2':'#AF52DE'}
};
const _FONT="-apple-system,'SF Pro Text','Helvetica Neue',sans-serif";

// ── Chart defaults ──────────────────────────────────────────────────────────
const CD={
  responsive:true,maintainAspectRatio:false,
  plugins:{legend:{display:false},tooltip:{backgroundColor:P.tipBg,borderColor:P.tipBorder,borderWidth:1,titleColor:P.tipTitle,bodyColor:P.tipBody,padding:8}},
  scales:{
    x:{grid:{color:P.grid},ticks:{color:P.tick,font:{family:_FONT,size:10},maxRotation:0}},
    y:{grid:{color:P.grid},ticks:{color:P.tick,font:{family:_FONT,size:10}},beginAtZero:true}
  }
};
function deep(a,b){const o={...a};for(const k in b){if(b[k]&&typeof b[k]==='object'&&!Array.isArray(b[k]))o[k]=deep(a[k]||{},b[k]);else o[k]=b[k];}return o;}
function mk(id,type,labels,datasets,ov={}){
  const el=document.getElementById(id);if(!el)return null;
  if(el._chart)el._chart.destroy();
  // Reversed y (pace) would fill the whole plot from the top; draw the line only.
  if(ov.scales&&ov.scales.y&&ov.scales.y.reverse)datasets.forEach(d=>{d.fill=false;});
  const c=new Chart(el,{type,data:{labels,datasets},options:deep(CD,ov)});
  el._chart=c;return c;
}
function pFmt(s){if(!s)return '—';s=Math.round(s);return `${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`;}
function plural(n,word){return `${n} ${word}${n===1?'':'s'}`;}
function esc(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
// Pace axis (seconds per mile): faster at the top, ticks on clean 15/30/60s steps.
// The shared defaults start every y axis at zero, which scrambles a reversed
// pace axis (5:00, 3:20, 6:40...), so pace charts must use this.
function paceY(values,extra={},robust=false){
  const v=(values||[]).filter(x=>x!=null&&isFinite(x));
  let lo=v.length?Math.min(...v):300, hi=v.length?Math.max(...v):900;
  if(robust&&v.length>20){   // stream data: ignore stops and GPS blips at the edges
    const sv=v.slice().sort((a,b)=>a-b), q=p=>sv[Math.min(sv.length-1,Math.floor(p*sv.length))];
    lo=q(.02); hi=q(.97);
  }
  const span=Math.max(hi-lo,30), step=span>600?120:span>240?60:span>90?30:15;
  return deep({reverse:true,beginAtZero:false,min:Math.floor((lo-step/2)/step)*step,max:Math.ceil((hi+step/2)/step)*step,
    grid:{color:P.grid},ticks:{stepSize:step,color:P.tick,font:{family:_FONT,size:10},callback:x=>pFmt(x)}},extra);
}

// ── Cache refresh ────────────────────────────────────────────────────────────
async function refreshData(){
  const btn=document.getElementById('refreshBtn');
  btn.textContent='...';btn.disabled=true;
  await fetch('/api/cache/clear',{method:'POST'});
  window._perfLoaded=false;
  window._fuelLoaded=false;
  window._trainLoaded=false;
  window._mealsLoaded=false;
  window._analyticsLoaded=false;
  location.reload();
}

// ── Tabs ────────────────────────────────────────────────────────────────────
const tabNames={'overview':'Overview','performance':'Performance','recovery':'Recovery','info':'Guide','fuel':'Fuel','train':'Train','meals':'Meals','analytics':'Analytics'};
function switchTab(name){
  document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('active',t.dataset.tab===name));
  document.querySelectorAll('.tab-page').forEach(p=>p.classList.toggle('active',p.id==='tab-'+name));
  const bread=document.getElementById('tabBread'); if(bread) bread.textContent=tabNames[name]||name;
  if(name==='performance' && !window._perfLoaded) loadPerformance();
  if(name==='fuel' && !window._fuelLoaded){ window._fuelLoaded=true; loadFuel(); }
  if(name==='meals' && !window._mealsLoaded){ window._mealsLoaded=true; loadMeals(); }
  if(name==='analytics' && !window._analyticsLoaded){ window._analyticsLoaded=true; loadAnalytics(); }
}

// ── Drawer ──────────────────────────────────────────────────────────────────
let drawerMap=null,drawerCharts=[],currentRunId=null;

function openRun(runId){
  if(runId===currentRunId)return;
  currentRunId=runId;
  const drawer=document.getElementById('drawer');
  document.querySelectorAll('.tab-page.active').forEach(p=>p.classList.add('drawer-open'));
  drawer.classList.add('open');
  history.pushState({drawerOpen:true,runId},'','#run-'+runId);
  document.getElementById('drawerBody').innerHTML='<div class="drawer-loading"><div class="spin"></div><div class="lmsg">loading run data...</div></div>';
  document.getElementById('drawerTitle').textContent='Loading...';
  drawerCharts.forEach(c=>c.destroy());drawerCharts=[];
  if(drawerMap){drawerMap.remove();drawerMap=null;}
  fetch(`/api/run/${runId}`)
    .then(async r=>{
      const text=await r.text();
      if(runId!==currentRunId)return;   // a newer run was opened meanwhile
      let data;
      try{data=JSON.parse(text);}
      catch(e){
        document.getElementById('drawerBody').innerHTML=`<div style="padding:16px;font-size:.75rem;color:var(--red)"><div style="margin-bottom:8px;font-weight:600">Server error</div><pre style="background:var(--bg2);border:1px solid var(--border);padding:10px;font-size:.65rem;color:var(--muted2);white-space:pre-wrap;overflow:auto">${text.slice(0,800)}</pre></div>`;
        return;
      }
      if(data.error){
        document.getElementById('drawerBody').innerHTML=`<div style="padding:16px;font-size:.75rem;color:var(--red)"><div style="margin-bottom:6px;font-weight:600">Error: ${data.error}</div>${data.traceback?`<pre style="background:var(--bg2);border:1px solid var(--border);padding:10px;font-size:.65rem;color:var(--muted2);white-space:pre-wrap;overflow:auto">${data.traceback}</pre>`:''}</div>`;
        return;
      }
      renderDrawer(data);
    })
    .catch(e=>{document.getElementById('drawerBody').innerHTML=`<div style="padding:16px;font-size:.75rem;color:var(--red)">Network error: ${e.message}</div>`;});
}
function closeDrawer(fromPopState){
  if(!currentRunId)return;
  currentRunId=null;
  document.getElementById('drawer').classList.remove('open');
  document.querySelectorAll('.tab-page').forEach(p=>p.classList.remove('drawer-open'));
  drawerCharts.forEach(c=>c.destroy());drawerCharts=[];
  if(drawerMap){drawerMap.remove();drawerMap=null;}
  if(!fromPopState && window.location.hash.startsWith('#run-')) history.back();
}

// Handle browser back/forward — close drawer instead of leaving page
window.addEventListener('popstate', e=>{
  if(!e.state || !e.state.drawerOpen) closeDrawer(true);
});
const HRZ_NAMES=['Warm-up','Easy','Aerobic','Threshold','Maximum'];
function zoneBlock(tr){
  const zm=tr.zone_minutes, f=tr.hr_floors||[];
  if(!zm||!zm.some(x=>x>0)){
    if(!tr.avg_hr) return '';
    return `<div class="sg-dz"><div class="sg-dz__head"><span class="t-label">Heart rate</span><span class="t-sub">avg ${Math.round(tr.avg_hr)} bpm · ${tr.intensity_pct}% of max ${tr.hr_max||''}</span></div><p class="t-sub" style="margin:4px 0 0">No zone timers for this run (no matching Garmin activity).</p></div>`;
  }
  const total=zm.reduce((a,b)=>a+b,0)||1;
  const ranges=f.map((v,i)=>i<4?`${v}–${f[i+1]-1}`:`${v}+`);
  const easy=Math.round((zm[0]+zm[1])/total*100);
  return `<div class="sg-dz">
    <div class="sg-dz__head"><span class="t-label">Time in heart-rate zones</span><span class="t-sub">${easy}% easy (Z1–2)</span></div>
    <div class="sg-dz__bar" role="img" aria-label="${zm.map((m,i)=>`Zone ${i+1}: ${Math.round(m)} minutes`).join(', ')}">${zm.map((m,i)=>m>0?`<span class="hrz-${i+1}" style="flex:${m}" title="Z${i+1} ${HRZ_NAMES[i]}: ${Math.round(m)} min"></span>`:'').join('')}</div>
    <ul class="sg-dz__legend">${zm.map((m,i)=>`<li><span class="sg-dz__sw hrz-${i+1}"></span><span>Z${i+1} ${HRZ_NAMES[i]}</span><b>${m>=1?Math.round(m)+' min':m>0?'<1 min':'—'}</b>${ranges[i]?`<em>${ranges[i]}</em>`:''}</li>`).join('')}</ul>
  </div>`;
}
function teCell(label,v,sub){
  return `<div class="t-cell"><div class="t-label">${label}</div><div class="t-val">${v??'—'}</div><div class="t-sub">${sub||''}</div></div>`;
}
function renderDrawer(data){
  const s=data.summary,st=data.streams,tr=s.training;
  document.getElementById('drawerTitle').textContent=s.name;
  const hasPace=st.pace&&st.pace.length>0,hasHR=st.hr&&st.hr.length>0,hasElev=st.elevation&&st.elevation.length>0,hasMap=st.latlng&&st.latlng.length>1,hasSplits=s.splits&&s.splits.length>0;
  const garmin=tr.load_source==='garmin';
  const teSub=v=>v==null?'':v<1?'No benefit':v<2?'Minor':v<3?'Maintaining':v<4?'Improving':v<5?'Highly improving':'Overreaching';
  const unit=(v,u)=>v!=='—'&&v!=null?`${v}${u}`:'—';
  document.getElementById('drawerBody').innerHTML=`
    <div id="runMap"></div>
    <div class="sg-dmeta"><div class="t-sub">${esc(s.date)} · ${esc(s.time_start)}${tr.te_label?` · <b>${esc(tr.te_label)}</b>`:''}</div>
      <a href="${s.strava_url}" target="_blank" rel="noopener" class="strava-link"><svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M15.387 17.944l-2.089-4.116h-3.065L15.387 24l5.15-10.172h-3.066m-7.008-5.599l2.836 5.598h4.172L10.463 0l-7 13.828h4.169"/></svg>View on Strava</a></div>
    <div class="meta-grid">
      <div class="meta-cell"><div class="meta-label">Distance</div><div class="meta-val">${s.miles} mi</div></div>
      <div class="meta-cell"><div class="meta-label">Avg pace</div><div class="meta-val">${s.avg_pace}/mi</div></div>
      <div class="meta-cell"><div class="meta-label">Moving time</div><div class="meta-val">${s.moving_time}</div></div>
      <div class="meta-cell"><div class="meta-label">Elevation gain</div><div class="meta-val">${s.elev_gain} ft</div></div>
      <div class="meta-cell"><div class="meta-label">Avg HR</div><div class="meta-val">${unit(s.avg_hr,' bpm')}</div></div>
      <div class="meta-cell"><div class="meta-label">Max HR</div><div class="meta-val">${unit(s.max_hr,' bpm')}</div></div>
      <div class="meta-cell"><div class="meta-label">Cadence</div><div class="meta-val">${unit(s.cadence,' spm')}</div></div>
      <div class="meta-cell"><div class="meta-label">${tr.stride_cm?'Stride length':'Calories'}</div><div class="meta-val">${tr.stride_cm?(tr.stride_cm/100).toFixed(2)+' m':unit(s.calories,typeof s.calories==='number'?' cal':'')}</div></div>
    </div>
    <div class="sg-dsec">Training effect</div>
    <div class="training-block">
      ${teCell('Training load',tr.training_load,garmin?'Garmin load':'Estimated (TRIMP)')}
      ${garmin?teCell('Aerobic',tr.aerobic_te!=null?tr.aerobic_te.toFixed(1):null,teSub(tr.aerobic_te)):teCell('Relative effort',tr.suffer_score,'Strava')}
      ${garmin?teCell('Anaerobic',tr.anaerobic_te!=null?tr.anaerobic_te.toFixed(1):null,teSub(tr.anaerobic_te)):teCell('Intensity',tr.intensity_pct?tr.intensity_pct+'%':null,'avg HR % of max')}
    </div>
    ${zoneBlock(tr)}
    ${hasPace||hasHR||hasElev?`
    <div class="sg-dsec">Over distance</div>
    <div class="stream-charts">
      ${hasPace?`<div class="sc-panel"><div class="sc-title">Pace /mi</div><div class="sc-wrap"><canvas id="dPaceChart"></canvas></div></div>`:''}
      ${hasHR?`<div class="sc-panel"><div class="sc-title">Heart Rate (bpm)</div><div class="sc-wrap"><canvas id="dHRChart"></canvas></div></div>`:''}
      ${hasElev?`<div class="sc-panel sc-panel--wide"><div class="sc-title">Elevation (ft)</div><div class="sc-wrap"><canvas id="dElevChart"></canvas></div></div>`:''}
    </div>`:''}
    ${hasSplits?`
    <div class="sg-dsec">Splits</div>
    <div class="splits-panel"><table class="dt"><thead><tr><th>${s.split_unit==='km'?'Km':'Mile'}</th><th>Pace /mi</th><th>HR</th><th>Elev Δ</th></tr></thead><tbody>
      ${s.splits.map(sp=>`<tr><td>${sp.split}</td><td class="tn">${sp.pace}</td><td class="tn">${sp.hr!=='—'?sp.hr+' bpm':'—'}</td><td class="tn">${sp.elev>0?'+':''}${sp.elev} ft</td></tr>`).join('')}
    </tbody></table></div>`:''}`;
  requestAnimationFrame(()=>{
    if(hasMap){
      drawerMap=L.map('runMap',{zoomControl:true,attributionControl:true});
      drawerMap.attributionControl.setPrefix(false);
      // CARTO basemaps now require an API key; OpenStreetMap tiles don't (attribution required)
      L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>'}).addTo(drawerMap);
      const line=L.polyline(st.latlng,{color:P.orange,weight:3,opacity:.9}).addTo(drawerMap);
      if(st.latlng.length>0){
        const si=L.divIcon({className:'',html:'<div class="sg-pin sg-pin--start" title="Start"></div>'});
        const ei=L.divIcon({className:'',html:'<div class="sg-pin sg-pin--end" title="Finish"></div>'});
        L.marker(st.latlng[0],{icon:si}).addTo(drawerMap);
        L.marker(st.latlng[st.latlng.length-1],{icon:ei}).addTo(drawerMap);
      }
      drawerMap.fitBounds(line.getBounds(),{padding:[12,12]});
    } else {
      document.getElementById('runMap').innerHTML='<div style="display:flex;align-items:center;justify-content:center;height:100%;color:var(--muted);font-size:.75rem">No GPS data available</div>';
    }
    const dLabels=st.distance.map(d=>d.toFixed(1));
    const so=deep({scales:{x:{ticks:{callback:(_,i)=>i%Math.ceil(dLabels.length/6)===0?dLabels[i]+'mi':'',font:{size:9}},grid:{color:P.grid}},y:{grid:{color:P.grid},ticks:{font:{size:9}}}}},{});
    if(hasPace&&document.getElementById('dPaceChart')){const c=mk('dPaceChart','line',dLabels,[{data:st.pace,borderColor:P.orange,backgroundColor:'rgba(255,149,0,.08)',borderWidth:1.5,fill:true,tension:0.3,pointRadius:0,spanGaps:true}],deep(so,{scales:{y:paceY(st.pace,{ticks:{font:{size:9}}},true)},plugins:{tooltip:{callbacks:{label:ctx=>ctx.parsed.y?` ${pFmt(ctx.parsed.y)}/mi`:''}}}}));if(c)drawerCharts.push(c);}
    if(hasHR&&document.getElementById('dHRChart')){const c=mk('dHRChart','line',dLabels,[{data:st.hr,borderColor:P.red,backgroundColor:'rgba(255,59,48,.08)',borderWidth:1.5,fill:true,tension:0.3,pointRadius:0,spanGaps:true}],deep(so,{scales:{y:{beginAtZero:false}},plugins:{tooltip:{callbacks:{label:ctx=>` ${ctx.parsed.y} bpm`}}}}));if(c)drawerCharts.push(c);}
    if(hasElev&&document.getElementById('dElevChart')){const c=mk('dElevChart','line',dLabels,[{data:st.elevation,borderColor:P.tick,backgroundColor:_dark()?'rgba(152,152,159,.18)':'rgba(108,108,112,.12)',borderWidth:1.5,fill:true,tension:0.3,pointRadius:0,spanGaps:true}],deep(so,{scales:{y:{beginAtZero:false}},plugins:{tooltip:{callbacks:{label:ctx=>` ${ctx.parsed.y} ft`}}}}));if(c)drawerCharts.push(c);}
  });
}

// ── Overview load ────────────────────────────────────────────────────────────
async function load(){
  const res=await fetch('/api/stats');
  if(!res.ok){document.querySelector('.lmsg').textContent='Failed to load.';return;}
  const d=await res.json();
  const t=d.totals;
  document.getElementById('topAthl').textContent=d.athlete?.firstname||'';
  document.getElementById('s-wk-mi').textContent=t.week.miles+' mi';
  document.getElementById('s-wk-sub').textContent=`${t.week.runs} run${t.week.runs!==1?'s':''} · ${t.week.time}`;
  document.getElementById('s-mo-mi').textContent=t.month.miles+' mi';
  document.getElementById('s-mo-sub').textContent=`${plural(t.month.runs,'run')} · ${t.month.time}`;
  document.getElementById('s-yr-mi').textContent=t.year.miles+' mi';
  document.getElementById('s-yr-sub').textContent=`${plural(t.year.runs,'run')} · ${t.year.time}`;
  document.getElementById('s-at-mi').textContent=t.all_miles+' mi';
  document.getElementById('s-at-sub').textContent=`${plural(t.all_runs,'run')} logged`;
  document.getElementById('s-str').textContent=plural(d.streaks.current,'day');
  document.getElementById('s-str-sub').textContent=`best: ${plural(d.streaks.best,'day')}`;

  // charts rendered after tiles are painted
  window._overviewData = d;
  document.addEventListener('keydown',e=>{if(e.key==='Escape')closeDrawer();});
  document.getElementById('loading').style.display='none';
  document.getElementById('dash-tab').style.display='block';
  requestAnimationFrame(()=>setTimeout(renderOverviewCharts, 0));
}

function renderOverviewCharts(){
  const d = window._overviewData;
  if(!d) return;
  const wkLabels=d.weekly_spark.labels.map(l=>{const dt=new Date(l+'T00:00');return dt.toLocaleDateString('en-US',{month:'short',day:'numeric'});});
  const wkChart=mk('wkChart','bar',wkLabels,
    [{data:d.weekly_spark.miles,backgroundColor:P.blue,borderRadius:6,borderSkipped:false}],{scales:{x:{grid:{display:false}}},plugins:{tooltip:{callbacks:{label:ctx=>` ${ctx.parsed.y} mi`}}}});
  if(wkChart){
    document.getElementById('wkChart').addEventListener('click',e=>{
      const pts=wkChart.getElementsAtEventForMode(e,'nearest',{intersect:true},false);
      if(!pts.length)return;
      const idx=pts[0].index;
      const weekLabel=wkLabels[idx];
      const runDetails=d.weekly_spark.run_details && d.weekly_spark.run_details[idx];
      const totalMiles=d.weekly_spark.miles[idx];
      if(runDetails && runDetails.length>0){
        showWeekPopover(weekLabel, {miles:totalMiles, runs:runDetails.length, run_details:runDetails}, d);
      }
    });
  }
  mk('moChart','bar',d.monthly_chart.labels,
    [{data:d.monthly_chart.miles,backgroundColor:P.blue,borderRadius:6,borderSkipped:false}],{scales:{x:{grid:{display:false}}},plugins:{tooltip:{callbacks:{label:ctx=>` ${ctx.parsed.y} mi`}}}});

  const paceChart=mk('paceChart','line',d.pace_trend.labels,[{
    data:d.pace_trend.pace_sec,borderColor:P.orange,backgroundColor:'rgba(255,149,0,0.07)',
    borderWidth:1.5,fill:true,tension:0.35,pointRadius:4,pointBackgroundColor:P.orange,pointHoverRadius:7
  }],{scales:{y:paceY(d.pace_trend.pace_sec),x:{grid:{display:false},ticks:{color:P.tick,font:{size:10},maxTicksLimit:8}}},plugins:{tooltip:{callbacks:{label:ctx=>` ${pFmt(ctx.parsed.y)} /mi`}}}});
  if(paceChart){document.getElementById('paceChart').addEventListener('click',e=>{const pts=paceChart.getElementsAtEventForMode(e,'nearest',{intersect:true},false);if(pts.length>0){const id=d.pace_trend.run_ids[pts[0].index];if(id)openRun(id);}});}

  // One hue: the buckets are an ordered scale, not categories
  mk('distChart','bar',d.dist_dist.labels,[{data:d.dist_dist.counts,backgroundColor:P.blue,borderRadius:6,borderSkipped:false}],{plugins:{tooltip:{callbacks:{label:ctx=>` ${ctx.parsed.y} run${ctx.parsed.y===1?'':'s'}`}}},scales:{x:{grid:{display:false}},y:{ticks:{precision:0}}}});

  const pg=document.getElementById('prGrid');
  [{label:'Longest Run',val:d.prs.longest?d.prs.longest.miles+' mi':'—',det:d.prs.longest?.date||'',id:d.prs.longest?.id},
   ...[['5k','5K'],['10k','10K'],['half','Half']].map(([k,lab])=>{const p=d.prs[k];return {label:`Best ${lab} pace`,val:p?p.pace+'/mi':'—',
     det:p?`≈ ${p.time} · ${p.date}`:`no ${lab.toLowerCase()}+ run yet`,id:p?.id,title:p?`Best average pace on a run of ${lab} or longer; the time is that pace over ${lab}.`:''};})
  ].forEach(p=>{const el=document.createElement('div');el.className='pr-item';if(p.title)el.title=p.title;el.innerHTML=`<div class="pr-type">${p.label}</div><div class="pr-val">${p.val}</div><div class="pr-det">${esc(p.det)}</div>`;if(p.id)el.onclick=()=>openRun(p.id);else el.style.cursor='default';pg.appendChild(el);});

  const wb=document.getElementById('wkBody');
  d.weekly_table.forEach((w,i)=>{const tr=document.createElement('tr');const lid=w.run_ids&&w.run_ids.length>0?w.run_ids[w.run_ids.length-1]:null;if(lid){tr.className='clickable';tr.onclick=()=>openRun(lid);}tr.innerHTML=`<td>${w.week} ${w.is_current?'<span class="bk bkb">now</span>':''}</td><td class="tn">${w.runs}</td><td><span class="bk bkg">${w.miles} mi</span></td><td class="tn">${w.pace}</td><td class="tn">${w.time}</td><td class="tn">${w.elev>0?w.elev+' ft':'—'}</td>`;wb.appendChild(tr);});

  const rb=document.getElementById('rcBody');
  const isMobile=window.innerWidth<=768;
  d.recent.forEach(r=>{
    if(isMobile){
      // Card row spanning all columns on mobile
      const tr=document.createElement('tr');
      tr.className='clickable';
      tr.onclick=()=>openRun(r.id);
      tr.innerHTML='<td colspan="7" style="padding:10px 12px">'
        +'<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">'
        +'<span style="font-weight:500;color:var(--text);font-size:.8rem">'+esc(r.name)+'</span>'
        +'<span class="bk bko">'+r.miles+' mi</span>'
        +'</div>'
        +'<div style="display:flex;gap:12px;font-size:.7rem;color:var(--muted2)">'
        +'<span>'+r.date+'</span>'
        +'<span>'+r.pace+'/mi</span>'
        +'<span>'+r.time+'</span>'
        +(r.hr!=='—'?'<span style="color:var(--red)">'+Math.round(r.hr)+' bpm</span>':'')
        +(r.elev>0?'<span style="color:var(--green)">'+r.elev+' ft</span>':'')
        +'</div>'
        +'</td>';
      rb.appendChild(tr);
    } else {
      const tr=document.createElement('tr');
      tr.className='clickable';
      tr.onclick=()=>openRun(r.id);
      tr.innerHTML='<td><span class="run-link">'+esc(r.name)+'</span></td><td class="tn">'+r.date+'</td><td><span class="bk bko">'+r.miles+'</span></td><td class="tn">'+r.pace+'</td><td class="tn">'+r.time+'</td><td class="tn">'+(r.hr!=='—'?Math.round(r.hr)+' bpm':'—')+'</td><td class="tn">'+(r.elev>0?r.elev+' ft':'—')+'</td>';
      rb.appendChild(tr);
    }
  });
}

// ── Performance tab load ────────────────────────────────────────────────────
let _prData=null, _activePR='5k';
async function loadPerformance(){
  window._perfLoaded=true;
  const res=await fetch('/api/performance');
  document.getElementById('perfLoading').style.display='none';
  if(!res.ok){document.getElementById('perfContent').innerHTML='<div style="padding:20px;color:var(--red);font-size:.75rem">Failed to load performance data.</div>';document.getElementById('perfContent').style.display='block';return;}
  const d=await res.json();
  document.getElementById('perfContent').style.display='block';
  _prData=d.pr_prog;

  // Status cards
  const tsb=d.current_tsb;
  const tsbEl=document.getElementById('p-tsb');
  tsbEl.textContent=tsb;
  tsbEl.className='tval '+(tsb>5?'state-good':tsb<-10?'state-bad':'');
  document.getElementById('p-tsb-sub').textContent=tsb>5?'✦ Fresh — good time to race':tsb<-10?'⚠ Fatigued — consider recovery':'→ Neutral';
  document.getElementById('p-tsb-sub').className='tdelta '+(tsb>5?'up':tsb<-10?'dn':'neu');

  document.getElementById('p-ctl').textContent=d.current_ctl;
  document.getElementById('p-ctl-sub').textContent='42-day rolling load';
  document.getElementById('p-atl').textContent=d.current_atl;
  document.getElementById('p-atl-sub').textContent='7-day rolling load';

  const sm=d.summary;
  if(sm.curr_pace){
    document.getElementById('p-pace').textContent=pFmt(sm.curr_pace)+'/mi';
    document.getElementById('p-pace-sub').textContent=`vs ${pFmt(sm.prev_pace||0)}/mi prior 8 wks`;
    if(sm.pace_delta!==null){
      const faster=sm.pace_delta>0;
      const secs=Math.abs(sm.pace_delta);
      document.getElementById('p-pace-delta').textContent=pFmt(secs)+' '+(faster?'faster':'slower')+' than prior period';
      document.getElementById('p-pace-delta').className='tdelta '+(faster?'up':'dn');
    }
  }

  const ft=document.getElementById('fitTag');
  if(ft) ft.textContent='16 weeks · '+(d.load_source==='garmin'?'Garmin training load, all sports':'run load estimated from heart rate');
  // Fitness curve (CTL/ATL/TSB)
  mk('fitChart','line',d.fitness_curve.labels,[
    {label:'Fitness (CTL)',data:d.fitness_curve.ctl,borderColor:P.blue,backgroundColor:'rgba(0,122,255,.06)',borderWidth:2,fill:true,tension:0.4,pointRadius:0},
    {label:'Fatigue (ATL)',data:d.fitness_curve.atl,borderColor:P.orange,backgroundColor:'transparent',borderWidth:1.5,fill:false,tension:0.4,pointRadius:0},
    {label:'Form (TSB)',data:d.fitness_curve.tsb,borderColor:P.green,backgroundColor:'rgba(52,199,89,.06)',borderWidth:1,borderDash:[3,3],fill:false,tension:0.4,pointRadius:0},
  ],{plugins:{legend:{display:true,labels:{color:P.tick,font:{family:_FONT,size:10},boxWidth:12}}},scales:{x:{grid:{color:P.grid},ticks:{color:P.tick,font:{size:10},maxTicksLimit:10}},y:{grid:{color:P.grid},ticks:{color:P.tick,font:{size:10}}}}});

  // Rolling pace
  if(d.weekly_pace.length>0){
    mk('rollingPaceChart','line',d.weekly_pace.map(w=>w.label),[{
      data:d.weekly_pace.map(w=>w.pace_sec),borderColor:P.orange,backgroundColor:'rgba(255,149,0,.08)',
      borderWidth:2,fill:true,tension:0.4,pointRadius:3,pointBackgroundColor:P.orange
    }],{scales:{y:paceY(d.weekly_pace.map(w=>w.pace_sec))},plugins:{tooltip:{callbacks:{label:ctx=>` ${pFmt(ctx.parsed.y)}/mi`}}}});
  }

  // Aerobic efficiency
  if(d.eff_trend.length>0){
    mk('effChart','line',d.eff_trend.map(e=>e.label),[{
      data:d.eff_trend.map(e=>e.eff),borderColor:P.purple,backgroundColor:'rgba(175,82,222,.08)',
      borderWidth:2,fill:true,tension:0.4,pointRadius:4,pointBackgroundColor:P.purple
    }],{plugins:{tooltip:{callbacks:{label:ctx=>{const e=d.eff_trend[ctx.dataIndex];return [` efficiency: ${e.eff}`,` avg pace: ${e.pace_fmt}/mi`,` avg HR: ${e.hr} bpm`];}}}},scales:{x:{grid:{color:P.grid},ticks:{color:P.tick,font:{size:10}}},y:{grid:{color:P.grid},ticks:{color:P.tick,font:{size:10}},beginAtZero:false}}});
  }

  // PR progression
  showPR('5k');

  // Check Ollama status
  checkOllama();

  // Long runs
  if(d.long_run_chart.labels.length===0){
    const lr=document.getElementById('longRunChart');
    if(lr) lr.parentElement.innerHTML='<div class="sg-empty">No runs of 7.5 mi or longer yet. Your next long run will start this chart.</div>';
  } else {
    mk('longRunChart','bar',d.long_run_chart.labels,[
      {data:d.long_run_chart.miles,backgroundColor:'rgba(0,122,255,.65)',borderRadius:6,borderSkipped:false,yAxisID:'y'},
    ],{scales:{x:{grid:{color:P.grid},ticks:{color:P.tick,font:{size:9},maxRotation:45}},y:{grid:{color:P.grid},ticks:{color:P.tick,font:{size:10}},beginAtZero:true}},plugins:{tooltip:{callbacks:{label:ctx=>` ${ctx.parsed.y} mi`}}}});
  }

  // Heatmap
  const grid=document.getElementById('heatmapGrid');
  grid.innerHTML='';
  d.heatmap.forEach(cell=>{
    const div=document.createElement('div');
    div.className=`hm-cell hm-${cell.level}`;
    div.title=cell.miles>0?`${cell.date}: ${cell.miles} mi`:cell.date;
    grid.appendChild(div);
  });
  // month labels: one slot per week column, label where a month starts
  const mlEl=document.getElementById('hmMonthLabels');
  const weeksCols=Math.ceil(d.heatmap.length/7);
  let lastMonth='', html='';
  for(let w=0;w<weeksCols;w++){
    const cell=d.heatmap[w*7]; if(!cell) break;
    const mo=cell.date.slice(0,7);
    html+=`<span>${mo!==lastMonth&&w<weeksCols-1?new Date(cell.date+'T00:00').toLocaleDateString('en-US',{month:'short'}):''}</span>`;
    lastMonth=mo;
  }
  mlEl.innerHTML=html;
  mlEl.style.gridTemplateColumns=`repeat(${weeksCols}, var(--hm-cell, 10px))`;
  const hmTitle=c=>c.miles>0?`${c.date}: ${c.miles} mi`:`${c.date}: no run`;
  grid.querySelectorAll('.hm-cell').forEach((el,i)=>{el.title=hmTitle(d.heatmap[i]);});
}

function showPR(key){
  _activePR=key;
  ['5k','10k','hm'].forEach(k=>{const btn=document.getElementById('pr'+k.replace('5k','5k').replace('10k','10k').replace('hm','Hm')+'Btn');if(btn){btn.style.color=k===key?'var(--orange)':'';btn.style.borderColor=k===key?'var(--orange)':'';}});
  if(!_prData)return;
  const pts=_prData[key]||[];
  if(pts.length===0){mk('prProgChart','line',[],[]);return;}
  mk('prProgChart','line',pts.map(p=>p.date),[{
    data:pts.map(p=>p.pace_sec),borderColor:P.red,backgroundColor:'rgba(255,59,48,.08)',
    borderWidth:2,fill:true,tension:0.3,pointRadius:5,pointBackgroundColor:P.red,pointHoverRadius:8
  }],{scales:{y:paceY(pts.map(p=>p.pace_sec))},plugins:{tooltip:{callbacks:{label:ctx=>` Best pace: ${pFmt(ctx.parsed.y)}/mi`}}}});
}

// ── AI Insights ─────────────────────────────────────────────────────────────
async function checkOllama(){
  try{
    const res=await fetch('/api/ai/status');
    const data=await res.json();
    const el=document.getElementById('insightsPlaceholder');
    if(!el)return;
    if(data.available && data.models.length>0){
      el.innerHTML=`Ready · <span style="color:var(--orange)">Claude Haiku</span> · ~$0.0003 per analysis<br><span style="font-size:.65rem;opacity:.7">Click Generate insights to analyze your last 12 weeks of training</span>`;
      document.getElementById('insightBtn').disabled=false;
    } else {
      el.innerHTML=`Add <code style="color:var(--green);font-size:.7rem">ANTHROPIC_API_KEY=sk-ant-...</code> to your <code style="color:var(--green);font-size:.7rem">.env</code> file.<br><a href="https://console.anthropic.com" target="_blank" style="color:var(--blue)">Get a key at console.anthropic.com</a> · Claude Haiku costs ~$0.0003 per use<br><span style="font-size:.65rem;opacity:.7">Then restart the server</span>`;
      document.getElementById('insightBtn').disabled=true;
    }
  } catch(e){
    const el=document.getElementById('insightsPlaceholder');
    if(el) el.innerHTML='Could not check AI status.';
  }
}

async function loadInsights(){
  const btn=document.getElementById('insightBtn');
  btn.disabled=true; btn.textContent='Analyzing...';
  document.getElementById('insightsBody').innerHTML='<div class="insights-loading"><div class="spin"></div><div class="lmsg" id="insightProgress">Analyzing...</div></div>';
  let dots=0;
  const prog=setInterval(()=>{
    const el=document.getElementById('insightProgress');
    if(el){dots=(dots+1)%4; el.textContent='Analyzing your training data'+'.'.repeat(dots);}
  },600);
  try{
    const res=await fetch('/api/insights'+(btn.textContent.startsWith('Regen')||btn.dataset.done?'?force=1':''));
    clearInterval(prog);
    const data=await res.json();
    if(data.error){
      document.getElementById('insightsBody').innerHTML='<div style="padding:14px;color:var(--red);font-size:.75rem">'+data.error+'</div>';
      btn.disabled=false; btn.textContent='Generate insights';
      return;
    }
    const raw=data.insights||'';
    // Format: split on ** for bold, split on newlines for paragraphs
    const parts=raw.split('**');
    let html='';
    for(let i=0;i<parts.length;i++){
      html += i%2===1 ? '<strong>'+parts[i]+'</strong>' : parts[i].split('\n').join('<br>');
    }
    const modelTag=data.model ? '<span style="color:var(--blue)">'+data.model+'</span>' : 'AI';
    document.getElementById('insightsBody').innerHTML='<div class="insights-box">'+html+'<div style="margin-top:12px;font-size:.62rem;color:var(--sub)">Based on '+data.weeks_analyzed+' weeks &middot; Powered by '+modelTag+'</div></div>';
    btn.textContent='Regenerate'; btn.dataset.done='1'; btn.disabled=false;
  } catch(e){
    clearInterval(prog);
    document.getElementById('insightsBody').innerHTML='<div style="padding:14px;color:var(--red);font-size:.75rem">Error: '+e.message+'</div>';
    btn.disabled=false; btn.textContent='Generate insights';
  }
}


// ── Week popover ─────────────────────────────────────────────────────────────
function showWeekPopover(weekLabel, week, allData){
  // Remove any existing popover
  const existing=document.getElementById('weekPopover');
  if(existing)existing.remove();

  // Use pre-built run_details if available, otherwise fall back to recent lookup
  const runDetails = week.run_details || (week.run_ids||[]).map(id=>{
    const r=allData.recent.find(r=>r.id===id);
    return r || {id, name:'Run', miles:'?', pace:'—', date:'—'};
  });

  const pop=document.createElement('div');
  pop.id='weekPopover';
  pop.style.cssText='position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);background:var(--card);border:1px solid var(--hairline);border-radius:20px;padding:16px;z-index:500;min-width:280px;max-width:400px;box-shadow:0 8px 32px rgba(0,0,0,.6)';

  // Header
  const hdr=document.createElement('div');
  hdr.style.cssText='display:flex;justify-content:space-between;align-items:center;margin-bottom:10px';
  hdr.innerHTML='<span style="font-family:var(--font);font-weight:700;color:var(--text);font-size:.85rem">Week of '+weekLabel+'</span>'
    +'<span style="font-size:.72rem;color:var(--green)">'+week.miles+' mi · '+week.runs+' run'+(week.runs!==1?'s':'')+'</span>';
  pop.appendChild(hdr);

  // Run rows
  runDetails.forEach(r=>{
    const row=document.createElement('div');
    row.style.cssText='display:flex;justify-content:space-between;align-items:center;padding:8px;border-radius:2px;cursor:pointer;border-bottom:1px solid var(--inset)';
    row.innerHTML='<span style="font-size:.78rem;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:180px">'+esc(r.name)+'</span>'
      +'<span style="font-size:.75rem;color:var(--orange);margin-left:8px;white-space:nowrap">'+esc(r.miles)+' mi &nbsp; '+esc(r.pace)+'/mi</span>';
    row.addEventListener('mouseover',()=>{row.style.background='var(--inset)';});
    row.addEventListener('mouseout',()=>{row.style.background='';});
    row.addEventListener('click',()=>{closePopover();openRun(r.id);});
    pop.appendChild(row);
  });

  // Footer
  const ftr=document.createElement('div');
  ftr.style.cssText='margin-top:10px;text-align:right';
  const closeBtn=document.createElement('button');
  closeBtn.textContent='close';
  closeBtn.style.cssText='background:none;border:1px solid var(--hairline);color:var(--sub);font-size:.68rem;padding:3px 10px;cursor:pointer;border-radius:2px;font-family:JetBrains Mono,monospace';
  closeBtn.addEventListener('click',closePopover);
  ftr.appendChild(closeBtn);
  pop.appendChild(ftr);

  const overlay=document.createElement('div');
  overlay.id='weekPopoverOverlay';
  overlay.style.cssText='position:fixed;inset:0;z-index:499;background:rgba(0,0,0,.4)';
  overlay.onclick=closePopover;

  document.body.appendChild(overlay);
  document.body.appendChild(pop);
}

function closePopover(){
  const p=document.getElementById('weekPopover');
  const o=document.getElementById('weekPopoverOverlay');
  if(p)p.remove();
  if(o)o.remove();
}

// ── Fuel Tab ─────────────────────────────────────────────────────────────────

let _fuelData = null;

async function loadFuel() {
  const content = document.getElementById('fuelContent');
  const loading = document.getElementById('fuelLoading');
  if (!content || !loading) return;

  loading.style.display = 'flex';
  content.style.display = 'none';

  try {
    const res = await fetch('/api/fuel/plan');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const d = await res.json();
    if (d.error) throw new Error(d.error);
    _fuelData = d;
    loading.style.display = 'none';
    content.style.display = 'block';
    renderFuel(d);
  } catch (e) {
    loading.style.display = 'none';
    content.innerHTML = `<div style="padding:20px;color:var(--red);font-size:.75rem">Error loading fuel plan: ${e.message}</div>`;
    content.style.display = 'block';
  }
}

function renderFuel(d) {
  renderFuelHeader(d);
  renderFuelCalendar(d.days);
  // Show today's detail by default
  const today = d.days.find(day => day.is_today);
  if (today) renderFuelDetail(today);
}

function renderFuelHeader(d) {
  // Weight display
  const weightEl = document.getElementById('fuelWeight');
  if (weightEl) weightEl.textContent = d.weight_lbs + ' lbs';

  // Google Calendar status
  const gcEl = document.getElementById('fuelGCStatus');
  if (gcEl) gcEl.innerHTML = runnaStatusHtml(d);

  // Today summary tiles
  const today = d.days.find(day => day.is_today);
  if (!today) return;
  const m = today.macros;
  const tiles = [
    { id: 'fuel-today-type',    val: today.timing.label,    cls: fuelTypeClass(today.day_type) },
    { id: 'fuel-today-cal',     val: m.calories.toLocaleString() + ' kcal', cls: '' },
    { id: 'fuel-today-carbs',   val: m.carbs_g + 'g',       cls: '' },
    { id: 'fuel-today-protein', val: m.protein_g + 'g',     cls: '' },
    { id: 'fuel-today-fat',     val: m.fat_g + 'g',         cls: '' },
  ];
  tiles.forEach(t => {
    const el = document.getElementById(t.id);
    if (el) { el.textContent = t.val; el.className = 'tval sm ' + t.cls; }
  });
}

// Day-type colors match the Today card and Train: rest blue, easy green,
// moderate/hard orange, long purple. (Fuel used red for rest, which read as a warning.)
function fuelDayTone(dayType) {
  const t = String(dayType || 'rest');
  if (t === 'long') return 'long';
  if (t === 'hard' || t === 'moderate') return 'quality';
  if (t === 'easy' || t.startsWith('rest_') && !/core|stretch/.test(t)) return 'easy';
  return 'rest';
}
function fuelTypeClass(dayType) { return 'tone-' + fuelDayTone(dayType); }
function fuelColorStyle(color, dayType) { return 'var(--day-' + fuelDayTone(dayType) + ')'; }

// ── Merged schedule entries (Strava + Runna) ─────────────────────────────────
const ENTRY_STATUS = {
  completed: { label: '✓ Completed', short: '✓', color: 'var(--green)',  bg: 'rgba(52,199,89,.12)' },
  unplanned: { label: '● Unplanned', short: '+', color: 'var(--orange)', bg: 'rgba(255,149,0,.12)' },
  planned:   { label: '◆ Planned',   short: '◆', color: 'var(--blue)',   bg: 'rgba(0,122,255,.12)' },
};

function runnaStatusHtml(d) {
  const link = function(text) {
    return '<a href="/google/login" style="color:var(--accent);font-size:13px;font-weight:600;text-decoration:none;background:var(--accent-tint);padding:6px 12px;border-radius:999px">' + text + '</a>';
  };
  if (!d.google_connected || d.runna_status === 'not_connected') return link('Connect Runna calendar');
  if (d.runna_status === 'auth_expired') return link('Reconnect Runna calendar');
  if (d.runna_status === 'no_calendar') return '<span class="bk">No Runna calendar found</span>';
  if (d.runna_status === 'error') return '<span class="bk">Runna calendar unavailable</span>';
  return '<span class="bk bkg">◆ Runna connected</span>';
}

function escHtml(str) {
  return String(str == null ? '' : str).replace(/[&<>"']/g, function(c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}

function fmtEntryDuration(sec) {
  if (!sec) return '';
  const total = Math.round(sec / 60), h = Math.floor(total / 60), m = total % 60;   // no "1h 60m"
  return h ? h + 'h ' + m + 'm' : m + ' min';
}

// Rest-type planned entries (Runna "rest day" events) are not workouts to display
function visibleEntries(day) {
  return (day.entries || []).filter(function(e) { return !(e.status === 'planned' && e.day_type === 'rest'); });
}

function entryMetaText(e) {
  const parts = [];
  if (e.miles > 0) parts.push(e.miles + ' mi');
  if (e.status === 'planned' && e.minutes) parts.push(fmtEntryDuration(e.minutes * 60));
  if (e.status !== 'planned') {
    if (e.moving_time) parts.push(fmtEntryDuration(e.moving_time));
    if (e.pace && e.pace !== '—') parts.push(e.pace + '/mi');
    if (e.avg_hr) parts.push(Math.round(e.avg_hr) + ' bpm');
  }
  return parts.join(' · ');
}

function renderFuelCalendar(days) {
  const strip = document.getElementById('fuelStrip');
  if (!strip) return;
  strip.innerHTML = '';

  days.forEach(day => {
    const cell = document.createElement('div');
    cell.className = 'fuel-cell' + (day.is_today ? ' fuel-cell-today' : '') + (day.is_future ? ' fuel-cell-future' : '');
    cell.dataset.date = day.date;

    const dotColor = fuelColorStyle(day.color, day.peloton && day.day_type === 'rest' ? 'rest_' + day.peloton.category : day.day_type);
    const opacity  = day.is_past ? '0.55' : '1';

    // Show Peloton category label on rest days
    const cellTypeLabel = (day.day_type === 'rest' && day.peloton)
      ? day.peloton.category
      : day.day_type;
    const cellSubLabel = (day.day_type === 'rest' && day.peloton)
      ? '<div class="fuel-cell-pelo" style="opacity:' + opacity + '">🏋 pelo</div>'
      : '';

    const cellEntries = visibleEntries(day).map(function(e) {
      const st = ENTRY_STATUS[e.status];
      return '<div class="fuel-cell-entry" style="color:' + st.color + ';opacity:' + opacity + '">'
        + st.short + ' ' + (e.miles > 0 ? e.miles + ' mi' : escHtml(e.activity_type || 'plan')) + '</div>';
    }).join('');

    cell.innerHTML = `
      <div class="fuel-cell-dow">${day.dow}</div>
      <div class="fuel-cell-date">${day.display_date}</div>
      <div class="fuel-cell-dot" style="background:${dotColor};opacity:${opacity}"></div>
      <div class="fuel-cell-type" style="color:${dotColor};opacity:${opacity}">${cellTypeLabel}</div>
      ${cellEntries}
      ${cellSubLabel}
      <div class="fuel-cell-cal" style="opacity:${opacity}">${day.macros.calories}</div>
    `;

    cell.addEventListener('click', () => {
      document.querySelectorAll('.fuel-cell').forEach(c => c.classList.remove('fuel-cell-active'));
      cell.classList.add('fuel-cell-active');
      renderFuelDetail(day);
    });

    if (day.is_today) cell.classList.add('fuel-cell-active');
    strip.appendChild(cell);
  });
}

function fuelDetailEntries(day) {
  const list = visibleEntries(day);
  if (!list.length) return '';
  return '<div class="sched-list">' + list.map(function(e) {
    const st = ENTRY_STATUS[e.status];
    const planned = e.status === 'completed' && e.planned_title
      ? '<div class="sched-entry-plan">Planned: ' + escHtml(e.planned_title)
        + (e.planned_miles > 0 ? ' · ' + e.planned_miles + ' mi' : '') + '</div>'
      : '';
    return '<div class="sched-entry" style="border-left-color:' + st.color + '">'
      + '<div class="sched-entry-top"><span class="sched-chip" style="color:' + st.color + ';background:' + st.bg + '">' + st.label + '</span>'
      + '<span class="sched-entry-meta">' + escHtml(entryMetaText(e)) + '</span></div>'
      + '<div class="sched-entry-title">' + escHtml(e.title) + '</div>'
      + planned
      + '</div>';
  }).join('') + '</div>';
}

function renderFuelDetail(day) {
  const panel = document.getElementById('fuelDetail');
  if (!panel) return;

  const m  = day.macros;
  const t  = day.timing;
  const dotColor = fuelColorStyle(day.color, day.peloton && day.day_type === 'rest' ? 'rest_' + day.peloton.category : day.day_type);

  const sourceLabel = {
    strava:    '● Strava',
    runna:     '◆ Runna',
    plan:      '◇ Winter plan',
    rest:      '○ Rest day',
    projected: '◈ Projected',
  }[day.source] || day.source;

  const sourceColor = {
    strava:    'var(--orange)',
    runna:     'var(--blue)',
    plan:      'var(--blue)',
    rest:      'var(--muted)',
    projected: 'var(--purple)',
  }[day.source] || 'var(--muted)';

  // Macro bar widths
  const total = m.carbs_g * 4 + m.protein_g * 4 + m.fat_g * 9;
  const carbW    = total > 0 ? Math.round((m.carbs_g * 4)   / total * 100) : 0;
  const proteinW = total > 0 ? Math.round((m.protein_g * 4) / total * 100) : 0;
  const fatW     = total > 0 ? Math.round((m.fat_g * 9)     / total * 100) : 0;

  panel.innerHTML = `
    <div class="fuel-detail-header">
      <div>
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:3px">
          <div style="font-family:var(--sans);font-size:1rem;font-weight:700;color:${dotColor}">${t.label}</div>
          <div style="font-size:.65rem;color:${sourceColor}">${sourceLabel}</div>
        </div>
        <div style="font-size:.7rem;color:var(--muted)">${day.display_date}${day.run_name ? ' · ' + esc(day.run_name) : ''}${day.run_miles > 0 ? ' · ' + day.run_miles + ' mi' : ''}</div>
      </div>
      <div style="text-align:right">
        <div style="font-family:var(--sans);font-size:1.4rem;font-weight:700;color:var(--orange)">${m.calories}</div>
        <div style="font-size:.62rem;color:var(--muted)">kcal target</div>
      </div>
    </div>

    <div style="font-size:.68rem;color:var(--muted2);margin-bottom:10px;line-height:1.7">${t.summary}</div>
    ${(day.fuel_sessions || []).length > 1 ? `<div style="font-size:.68rem;color:var(--text);margin:-4px 0 10px">Fueled for ${day.fuel_sessions.length} sessions: ${day.fuel_sessions.map(esc).join(' + ')}</div>` : ''}

    ${fuelDetailEntries(day)}

    <!-- Macro bars -->
    <div style="margin-bottom:12px">
      <div style="display:flex;justify-content:space-between;font-size:.62rem;color:var(--muted);margin-bottom:4px">
        <span>Macros</span>
        <span>${m.carb_pct}% carbs · ${m.protein_pct}% protein · ${m.fat_pct}% fat</span>
      </div>
      <div style="display:flex;height:6px;border-radius:3px;overflow:hidden;gap:1px">
        <div style="width:${carbW}%;background:var(--blue)"></div>
        <div style="width:${proteinW}%;background:var(--green)"></div>
        <div style="width:${fatW}%;background:var(--orange)"></div>
      </div>
      <div class="fuel-macro-row">
        <div class="fuel-macro-cell">
          <div class="fuel-macro-label">Carbs</div>
          <div class="fuel-macro-val" style="color:var(--blue)">${m.carbs_g}g</div>
          <div class="fuel-macro-sub">${m.carb_pct}% · ${m.carbs_g * 4} kcal</div>
        </div>
        <div class="fuel-macro-cell">
          <div class="fuel-macro-label">Protein</div>
          <div class="fuel-macro-val" style="color:var(--green)">${m.protein_g}g</div>
          <div class="fuel-macro-sub">${m.protein_pct}% · ${m.protein_g * 4} kcal</div>
        </div>
        <div class="fuel-macro-cell">
          <div class="fuel-macro-label">Fat</div>
          <div class="fuel-macro-val" style="color:var(--orange)">${m.fat_g}g</div>
          <div class="fuel-macro-sub">${m.fat_pct}% · ${m.fat_g * 9} kcal</div>
        </div>
        <div class="fuel-macro-cell">
          <div class="fuel-macro-label">BMR</div>
          <div class="fuel-macro-val">${day.bmr}</div>
          <div class="fuel-macro-sub">base kcal</div>
        </div>
      </div>
    </div>

    <!-- Timing guidance -->
    ${t.pre || t.during || t.post ? `
    <div style="font-size:.62rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:6px">Timing</div>
    <div class="fuel-timing-grid">
      ${t.pre    ? `<div class="fuel-timing-cell"><div class="fuel-timing-label">PRE</div><div class="fuel-timing-text">${t.pre}</div></div>`    : ''}
      ${t.during ? `<div class="fuel-timing-cell"><div class="fuel-timing-label">DURING</div><div class="fuel-timing-text">${t.during}</div></div>` : ''}
      ${t.post   ? `<div class="fuel-timing-cell"><div class="fuel-timing-label">POST</div><div class="fuel-timing-text">${t.post}</div></div>`   : ''}
    </div>` : ''}

    <!-- Notes -->
    ${t.notes ? `
    <div style="margin-top:10px;background:var(--bg2);border:1px solid var(--border);border-radius:2px;padding:10px 12px">
      <div style="font-size:.62rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:4px">Coach note</div>
      <div style="font-size:.73rem;color:var(--muted2);line-height:1.8">${t.notes}</div>
    </div>` : ''}

    <!-- Peloton recommendation -->
    ${day.peloton && day.peloton.main ? `
    <div style="margin-top:10px;background:rgba(175,82,222,.06);border:1px solid rgba(175,82,222,.2);border-radius:2px;padding:10px 12px">
      <div style="font-size:.62rem;text-transform:uppercase;letter-spacing:.08em;color:var(--purple);margin-bottom:6px">◆ Peloton Cross-Training</div>
      <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:4px">
        <div>
          <div style="font-size:.82rem;font-weight:600;color:var(--text);margin-bottom:1px">${day.peloton.main.title}</div>
          <div style="font-family:var(--mono);font-size:.62rem;color:var(--muted)">${day.peloton.main.instructor} · ${day.peloton.main.duration_min} min · ${day.peloton.category.toUpperCase()}</div>
        </div>
        ${day.peloton.main.url ? `<a href="${day.peloton.main.url}" target="_blank" style="font-family:var(--mono);font-size:.6rem;color:var(--purple);text-decoration:none;border:1px solid rgba(175,82,222,.3);padding:3px 8px;border-radius:2px;background:rgba(175,82,222,.08);white-space:nowrap;margin-left:8px">Open →</a>` : ''}
      </div>
      <div style="font-size:.68rem;color:var(--muted2);font-style:italic;margin-bottom:${day.peloton.core_addon ? '6px' : '0'}">${day.peloton.reason}</div>
      ${day.peloton.core_addon ? `
      <div style="margin-top:6px;padding:6px 8px;background:rgba(0,122,255,.07);border:1px solid rgba(0,122,255,.2);border-radius:2px">
        <div style="font-family:var(--mono);font-size:.55rem;text-transform:uppercase;letter-spacing:.08em;color:var(--blue);margin-bottom:2px">+ Core add-on</div>
        <div style="font-size:.72rem;color:var(--muted2)">${day.peloton.core_addon.title} · ${day.peloton.core_addon.instructor} · ${day.peloton.core_addon.duration_min} min</div>
        ${day.peloton.core_addon.url ? `<a href="${day.peloton.core_addon.url}" target="_blank" style="font-family:var(--mono);font-size:.58rem;color:var(--blue);text-decoration:none;border:1px solid rgba(0,122,255,.3);padding:2px 6px;border-radius:2px;background:rgba(0,122,255,.07);display:inline-block;margin-top:4px">Open →</a>` : ''}
      </div>` : ''}
    </div>` : ''}
  `;
}

// Weight update
async function updateWeight() {
  const input = document.getElementById('fuelWeightInput');
  if (!input) return;
  const val = parseFloat(input.value);
  if (!val || val < 100 || val > 400) {
    input.style.borderColor = 'var(--red)';
    return;
  }
  input.style.borderColor = 'var(--border2)';

  // Write to .env via new endpoint
  const res = await fetch('/api/fuel/weight', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ weight_lbs: val }),
  });
  if (res.ok) {
    document.getElementById('fuelWeight').textContent = val + ' lbs';
    input.value = '';
    // Reload fuel plan with new weight
    window._fuelLoaded = false;
    loadFuel();
  }
}

// (fuel tab switching handled in main switchTab above)



// ── Meals Tab ─────────────────────────────────────────────────────────────────

let _mealsDB       = null;
let _mealsPlan     = 'standard_7day';
let _mealsDay      = null;
let _fuelDayType   = null;  // today's fuel day type from /api/fuel/plan

const DAY_TYPE_COLOR_MEALS = {
  rest: 'var(--red)', easy: 'var(--yellow)', moderate: 'var(--yellow)',
  hard: 'var(--green)', long: 'var(--green)'
};

async function loadMeals() {
  const content = document.getElementById('mealsContent');
  const loading = document.getElementById('mealsLoading');
  if (!content || !loading) return;
  loading.style.display = 'flex';
  content.style.display = 'none';

  try {
    // Load meals DB and today's fuel day type in parallel
    const [mealsRes, fuelRes] = await Promise.all([
      fetch('/api/meals'),
      fetch('/api/fuel/plan'),
    ]);
    if (!mealsRes.ok) throw new Error('Meals data not found — make sure meals.json is in your Stride folder');
    _mealsDB = await mealsRes.json();

    // Get today's day type from fuel plan
    if (fuelRes.ok) {
      const fd = await fuelRes.json();
      const today = fd.days && fd.days.find(d => d.is_today);
      if (today) _fuelDayType = today.day_type;
    }

    loading.style.display = 'none';
    content.style.display = 'block';
    renderMealsPlan(_mealsPlan);
  } catch(e) {
    loading.style.display = 'none';
    content.innerHTML = '<div style="padding:20px;color:var(--red);font-size:.75rem">' + e.message + '</div>';
    content.style.display = 'block';
  }
}

function onMealsPlanChange() {
  _mealsPlan = document.getElementById('mealsPlanSelect').value;
  _mealsDay  = null;
  renderMealsPlan(_mealsPlan);
}

function renderMealsPlan(planKey) {
  const plan = _mealsDB && _mealsDB.plans && _mealsDB.plans[planKey];
  if (!plan) return;

  // Update description
  const descEl = document.getElementById('mealsPlanDesc');
  if (descEl) descEl.textContent = plan.description || '';

  // Build day tabs
  const tabsEl = document.getElementById('mealsDayTabs');
  if (!tabsEl) return;
  tabsEl.innerHTML = '';

  if (plan.type === 'periodized') {
    // 7-day periodized — tabs are day types
    const dayTypes = Object.keys(plan.days);
    dayTypes.forEach(function(dt) {
      const tab = document.createElement('div');
      tab.className = 'meals-day-tab' + (dt === (_mealsDay || _fuelDayType || 'easy') ? ' active' : '');
      const color = DAY_TYPE_COLOR_MEALS[dt] || 'var(--muted)';
      tab.innerHTML = '<span class="dot" style="background:' + color + '"></span>' + plan.days[dt].label;
      tab.onclick = function() {
        document.querySelectorAll('.meals-day-tab').forEach(function(t) { t.classList.remove('active'); });
        tab.classList.add('active');
        _mealsDay = dt;
        renderMealDay(plan, dt);
      };
      tabsEl.appendChild(tab);
    });
    // Show today's day type by default
    const defaultDay = _mealsDay || _fuelDayType || 'easy';
    renderMealDay(plan, defaultDay);

  } else if (plan.type === 'calendar') {
    // 30-day — tabs are weeks, then days
    const weeks = [...new Set(plan.days.map(function(d) { return d.week; }))].sort();
    weeks.forEach(function(w) {
      const tab = document.createElement('div');
      tab.className = 'meals-day-tab' + (w === 1 ? ' active' : '');
      tab.textContent = 'Week ' + w;
      tab.onclick = function() {
        document.querySelectorAll('.meals-day-tab').forEach(function(t) { t.classList.remove('active'); });
        tab.classList.add('active');
        renderMealsWeek(plan, w);
      };
      tabsEl.appendChild(tab);
    });
    renderMealsWeek(plan, 1);

  } else if (plan.type === 'library') {
    // Paleo — tabs by meal type
    const mealTypes = [...new Set(plan.meals.map(function(m) { return m.type; }))];
    mealTypes.forEach(function(mt) {
      const tab = document.createElement('div');
      tab.className = 'meals-day-tab' + (mt === 'breakfast' ? ' active' : '');
      tab.textContent = mt.charAt(0).toUpperCase() + mt.slice(1);
      tab.onclick = function() {
        document.querySelectorAll('.meals-day-tab').forEach(function(t) { t.classList.remove('active'); });
        tab.classList.add('active');
        renderMealsLibrary(plan, mt);
      };
      tabsEl.appendChild(tab);
    });
    renderMealsLibrary(plan, 'breakfast');
  }
}

function renderMealDay(plan, dayType) {
  const day = plan.days[dayType];
  if (!day) return;
  showDaySummary(day.meals);
  renderMealCards(day.meals);
}

function renderMealsWeek(plan, weekNum) {
  const weekDays = plan.days.filter(function(d) { return d.week === weekNum; });
  // Build inner day tabs
  const tabsEl = document.getElementById('mealsDayTabs');
  // Keep week tabs, add day sub-tabs below
  // For simplicity, show first day's meals and let user pick day
  const existing = Array.from(tabsEl.children);
  // Remove any day sub-tabs
  existing.forEach(function(t) {
    if (t.dataset.dtype === 'day') t.remove();
  });

  // Show all meals for the week as a flat grid, grouped by day
  const cards = document.getElementById('mealCards');
  const summary = document.getElementById('mealsDaySummary');
  if (summary) summary.style.display = 'none';
  if (!cards) return;
  cards.innerHTML = '';

  weekDays.forEach(function(day) {
    if (!day.meals || day.meals.length === 0) return;
    // Day header
    const header = document.createElement('div');
    header.style.cssText = 'grid-column:1/-1;font-family:var(--sans);font-size:.85rem;font-weight:700;color:var(--orange);padding:6px 0 4px;border-bottom:1px solid var(--border);margin-bottom:2px';
    header.textContent = day.day;
    cards.appendChild(header);
    day.meals.forEach(function(meal) {
      cards.appendChild(buildMealCard(meal));
    });
  });
}

function renderMealsLibrary(plan, mealType) {
  const meals = plan.meals.filter(function(m) { return m.type === mealType; });
  showDaySummary(null);
  renderMealCards(meals);
}

function showDaySummary(meals) {
  const summary = document.getElementById('mealsDaySummary');
  if (!summary) return;
  if (!meals || meals.length === 0) { summary.style.display = 'none'; return; }

  const totals = meals.reduce(function(acc, m) {
    return {
      cal:     acc.cal     + (m.cal     || 0),
      protein: acc.protein + (m.protein || 0),
      carbs:   acc.carbs   + (m.carbs   || 0),
      fat:     acc.fat     + (m.fat     || 0),
    };
  }, {cal:0, protein:0, carbs:0, fat:0});

  document.getElementById('mds-cal').textContent     = totals.cal;
  document.getElementById('mds-carbs').textContent   = Math.round(totals.carbs) + 'g';
  document.getElementById('mds-protein').textContent = Math.round(totals.protein) + 'g';
  document.getElementById('mds-fat').textContent     = Math.round(totals.fat) + 'g';

  const typeEl = document.getElementById('mds-type');
  if (typeEl && _fuelDayType && _mealsPlan === 'standard_7day') {
    typeEl.textContent = _fuelDayType.toUpperCase() + ' DAY';
    typeEl.style.color = DAY_TYPE_COLOR_MEALS[_fuelDayType] || 'var(--muted)';
  } else if (typeEl) {
    typeEl.textContent = '';
  }
  summary.style.display = 'flex';
}

function renderMealCards(meals) {
  const cards = document.getElementById('mealCards');
  if (!cards) return;
  cards.innerHTML = '';
  meals.forEach(function(meal) {
    cards.appendChild(buildMealCard(meal));
  });
}

function buildMealCard(meal) {
  const card = document.createElement('div');
  card.className = 'meal-card-s';

  const typeLabel = meal.type || 'Meal';
  const macroHtml =
    '<span style="color:var(--blue)">' + (meal.carbs || meal.c || 0) + 'g C</span> ' +
    '<span style="color:var(--green)">' + (meal.protein || meal.p || 0) + 'g P</span> ' +
    '<span style="color:var(--orange)">' + (meal.fat || meal.f || 0) + 'g F</span> ' +
    '<span style="color:var(--muted2)">' + (meal.cal || 0) + ' cal</span>';

  const desc = meal.desc || meal.description || '';
  const tags = meal.tags || [];
  const ingredients = meal.ingredients || [];
  const steps = meal.steps || [];
  const hasDetail = ingredients.length > 0 || steps.length > 0;

  const tagsHtml = tags.map(function(t) {
    return '<span class="meal-tag">' + t + '</span>';
  }).join('');

  card.innerHTML =
    '<div class="meal-card-header">' +
      '<span class="meal-card-label">' + typeLabel + '</span>' +
      '<div class="meal-card-macros">' + macroHtml + '</div>' +
    '</div>' +
    '<div class="meal-card-body">' +
      '<div class="meal-card-name">' + meal.name + '</div>' +
      (desc ? '<div class="meal-card-desc">' + desc + '</div>' : '') +
      (tagsHtml ? '<div class="meal-card-tags">' + tagsHtml + '</div>' : '') +
      (hasDetail ? '<div class="meal-expand" id="expand-' + Math.random().toString(36).substr(2,6) + '" style="display:none">' +
        (ingredients.length ? '<div class="meal-expand-title">Ingredients</div><ul>' + ingredients.map(function(i){ return '<li>' + i + '</li>'; }).join('') + '</ul>' : '') +
        (steps.length ? '<div class="meal-expand-title" style="margin-top:8px">Steps</div><ol>' + steps.map(function(s){ return '<li>' + s + '</li>'; }).join('') + '</ol>' : '') +
      '</div>' : '') +
      (hasDetail ? '<div style="font-family:var(--mono);font-size:.58rem;color:var(--muted);margin-top:6px;cursor:pointer" onclick="toggleMealExpand(this)">▸ Show ingredients & steps</div>' : '') +
    '</div>';

  return card;
}

function toggleMealExpand(el) {
  const body = el.parentElement;
  const expand = body.querySelector('.meal-expand');
  if (!expand) return;
  const open = expand.style.display !== 'none';
  expand.style.display = open ? 'none' : 'block';
  el.textContent = open ? '▸ Show ingredients & steps' : '▾ Hide';
}



// ── Analytics Tab ─────────────────────────────────────────────────────────────

let _weightChart = null;

async function loadAnalytics() {
  const content = document.getElementById('analyticsContent');
  const loading = document.getElementById('analyticsLoading');
  if (!content || !loading) return;
  loading.style.display = 'flex';
  content.style.display = 'none';
  try {
    await Promise.all([loadZones(), loadWeightChart(), loadRacePlan(), loadShoes()]);
    loading.style.display = 'none';
    content.style.display = 'block';
  } catch(e) {
    loading.style.display = 'none';
    content.innerHTML = '<div style="padding:20px;color:var(--red);font-size:.75rem">Error: ' + e.message + '</div>';
    content.style.display = 'block';
  }
}

// ── HR Zone Distribution ──────────────────────────────────────────────────────

const SPORT_LABEL={run:'Runs',ride:'Rides',burn:'Burn',strength:'Strength',other:'Other'};
function zoneBar(mins,cls){
  const t=mins.reduce((a,b)=>a+b,0)||1;
  return `<div class="sg-zbar ${cls||''}" role="img" aria-label="${mins.map((m,i)=>`Zone ${i+1} ${m} min`).join(', ')}">${mins.map((m,i)=>m>0?`<span class="hrz-${i+1}" style="flex:${m}" title="Z${i+1}: ${m} min (${Math.round(m/t*100)}%)"></span>`:'').join('')}</div>`;
}
async function loadZones() {
  const el = document.getElementById('zoneContent');
  if (!el) return;
  const weeks = document.getElementById('zoneWeeksSelect') ? document.getElementById('zoneWeeksSelect').value : 4;
  el.innerHTML = '<div class="sg-sub" style="font-size:13px">Loading…</div>';
  try {
    const res = await fetch('/api/hr/zones?weeks=' + weeks);
    const d = await res.json();
    if (!res.ok || d.error || !d.zones) { el.innerHTML = '<div class="sg-sub">No heart-rate data available.</div>'; return; }
    const mins = d.zones.map(z => z.minutes);
    if (!mins.some(m => m > 0)) { el.innerHTML = '<div class="sg-sub">No heart-rate data in this period.</div>'; return; }
    const easy = d.easy_pct;
    const verdict = easy >= 75 ? ['good','On target','Most of your training is easy, which builds aerobic fitness without piling on fatigue.']
                  : easy >= 60 ? ['warn','A bit hard','Aim for about 80% easy. Slow your easy sessions down a notch.']
                  : ['bad','Too hard','Most of your time is moderate or harder. Make easy days truly easy and keep the hard days for key sessions.'];
    const floors = d.zones.map(z => z.range);
    let html = `<div class="sg-ib">
      <div class="sg-ib__head"><div><span class="sg-ib__big">${easy}%</span> <span class="sg-label">easy (Z1–2) · target ~80%</span></div>
        <span class="sg-pill sg-pill--status" data-state="${verdict[0]==='good'?'good':verdict[0]==='warn'?'warn':'bad'}">${verdict[1]}</span></div>
      <p class="sg-viz__note" style="margin:0">${verdict[2]}</p>
      ${zoneBar(mins,'sg-zbar--lg')}
      <ul class="sg-dz__legend">${d.zones.map((z,i)=>`<li><span class="sg-dz__sw hrz-${i+1}"></span><span>${esc(z.label)}</span><b>${z.minutes>=60?Math.floor(z.minutes/60)+'h '+(z.minutes%60)+'m':z.minutes+' min'}</b><em>${esc(z.range)}</em></li>`).join('')}</ul>`;
    const sports = Object.entries(d.by_sport || {}).filter(([,v]) => v.reduce((a,b)=>a+b,0) >= 15);
    if (sports.length) {
      html += `<div class="sg-ib__sports"><div class="sg-label">By sport</div>`;
      sports.forEach(([k,v]) => {
        const t = v.reduce((a,b)=>a+b,0), e = Math.round((v[0]+v[1])/t*100);
        html += `<div class="sg-ib__row"><span class="sg-ib__name"><span class="sg-dot" data-sport="${k}"></span>${SPORT_LABEL[k]||k}</span>${zoneBar(v)}<span class="sg-ib__pct">${e}% easy</span></div>`;
      });
      html += `</div>`;
      const run = (d.by_sport||{}).run;
      if (run) {
        const t = run.reduce((a,b)=>a+b,0), e = Math.round((run[0]+run[1])/t*100);
        const z3 = (floors[2]||'').split('–')[0];
        if (t >= 30 && e < 60) html += `<p class="sg-callout"><b>Your runs are only ${e}% easy.</b> On easy days, keep heart rate under ${z3} bpm, even if that means slowing down or walking hills.</p>`;
      }
    }
    html += `<p class="sg-viz__note" style="margin-top:8px">${d.total_hours} hrs with heart rate · zones from ${d.hr_source==='garmin'?'your Garmin settings':d.hr_source==='observed'?'your highest recorded HR ('+d.max_hr+' bpm)':'a 190 bpm default'}</p></div>`;
    el.innerHTML = html;
  } catch(e) { el.innerHTML = '<div class="sg-sub">Couldn\'t load heart-rate zones.</div>'; }
}

// ── Weight Chart ──────────────────────────────────────────────────────────────

async function loadWeightChart() {
  try {
    const res = await fetch('/api/weight/history');
    if (!res.ok) return;
    const d = await res.json();
    const entries = d.entries || [];
    const emptyEl = document.getElementById('weightEmpty');
    const canvas  = document.getElementById('weightChart');
    if (!canvas) return;

    if (entries.length < 2) {
      if (emptyEl) emptyEl.style.display = 'block';
      canvas.style.display = 'none';
      return;
    }
    if (emptyEl) emptyEl.style.display = 'none';
    canvas.style.display = 'block';

    const labels = entries.map(function(e) {
      const d = new Date(e.date + 'T12:00:00');   // local noon, not UTC midnight (the day before here)
      return (d.getMonth()+1) + '/' + d.getDate();
    });
    const weights = entries.map(function(e) { return e.weight; });
    const minW = Math.min(...weights) - 3;
    const maxW = Math.max(...weights) + 3;

    if (_weightChart) _weightChart.destroy();

    // Draw with canvas 2D directly (no Chart.js dependency needed here)
    const ctx = canvas.getContext('2d');
    const W = canvas.offsetWidth || 300;
    const H = 140;
    canvas.width = W;
    canvas.height = H;

    const padL = 40, padR = 10, padT = 10, padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    ctx.clearRect(0, 0, W, H);

    // Grid lines
    ctx.strokeStyle = P.grid;
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
      const y = padT + (plotH / 4) * i;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W-padR, y); ctx.stroke();
      const val = Math.round(maxW - ((maxW - minW) / 4) * i);
      ctx.fillStyle = P.tick;
      ctx.font = '9px monospace';
      ctx.textAlign = 'right';
      ctx.fillText(val, padL - 4, y + 3);
    }

    // Goal line if weight > 200
    const goalW = 200;
    if (goalW >= minW && goalW <= maxW) {
      const gy = padT + plotH * (1 - (goalW - minW) / (maxW - minW));
      ctx.strokeStyle = P.red+'40';
      ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(padL, gy); ctx.lineTo(W-padR, gy); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = P.red;
      ctx.font = '9px monospace';
      ctx.textAlign = 'left';
      ctx.fillText('goal', padL + 4, gy - 3);
    }

    // Line
    ctx.strokeStyle = P.orange;
    ctx.lineWidth = 2;
    ctx.beginPath();
    entries.forEach(function(e, i) {
      const x = padL + (i / (entries.length - 1)) * plotW;
      const y = padT + plotH * (1 - (e.weight - minW) / (maxW - minW));
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Dots
    entries.forEach(function(e, i) {
      const x = padL + (i / (entries.length - 1)) * plotW;
      const y = padT + plotH * (1 - (e.weight - minW) / (maxW - minW));
      ctx.fillStyle = P.orange;
      ctx.beginPath(); ctx.arc(x, y, 3, 0, Math.PI*2); ctx.fill();
    });

    // X labels (show every nth)
    const step = Math.max(1, Math.floor(entries.length / 6));
    ctx.fillStyle = P.tick;
    ctx.font = '9px monospace';
    ctx.textAlign = 'center';
    entries.forEach(function(e, i) {
      if (i % step !== 0 && i !== entries.length - 1) return;
      const x = padL + (i / (entries.length - 1)) * plotW;
      ctx.fillText(labels[i], x, H - 6);
    });

  } catch(e) { console.error('weight chart error', e); }
}

async function logWeight() {
  const input = document.getElementById('weightLogInput');
  if (!input) return;
  const val = parseFloat(input.value);
  if (!val || val < 100 || val > 400) { input.style.borderColor = 'var(--red)'; return; }
  input.style.borderColor = 'var(--border2)';
  const n = new Date();   // local date: toISOString() is already tomorrow in the evening
  const today = n.getFullYear() + '-' + String(n.getMonth()+1).padStart(2,'0') + '-' + String(n.getDate()).padStart(2,'0');
  await fetch('/api/weight/history', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({weight_lbs: val, date: today}),
  });
  input.value = '';
  loadWeightChart();
}

// ── Race Planner ──────────────────────────────────────────────────────────────

async function loadRacePlan() {
  try {
    const res = await fetch('/api/race/plan');
    if (!res.ok) return;
    const d = await res.json();
    renderRacePlan(d);
  } catch(e) { console.error('race plan error', e); }
}

function renderRacePlan(d) {
  const el = document.getElementById('racePlanContent');
  if (!el) return;
  if (!d.race) {
    el.innerHTML = '<div style="color:var(--muted);font-size:.7rem">No race set. Add one above to see your training phases.</div>';
    return;
  }

  const r = d.race;
  let html = '<div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:10px;padding-bottom:8px;border-bottom:1px solid var(--border)">' +
    '<div>' +
      '<div style="font-family:var(--sans);font-size:1rem;font-weight:700;color:var(--orange)">' + r.name + '</div>' +
      '<div style="font-family:var(--mono);font-size:.65rem;color:var(--muted)">' + r.distance + ' · ' + r.date + '</div>' +
    '</div>' +
    '<div style="text-align:right">' +
      '<div style="font-family:var(--sans);font-size:1.3rem;font-weight:700;color:' + (d.days_out <= 14 ? 'var(--red)' : 'var(--text)') + '">' + d.days_out + '</div>' +
      '<div style="font-family:var(--mono);font-size:.58rem;color:var(--muted)">days out</div>' +
    '</div>' +
  '</div>';

  d.phases.forEach(function(phase, i) {
    const isCurrent = d.current_phase && phase.name === d.current_phase.name;
    html += '<div class="race-phase' + (isCurrent ? ' current' : '') + '">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">' +
        '<div class="race-phase-name" style="color:' + (isCurrent ? 'var(--orange)' : 'var(--text)') + '">' +
          phase.name + (isCurrent ? ' ← you are here' : '') +
        '</div>' +
        '<div style="font-family:var(--mono);font-size:.62rem;color:var(--muted)">' + phase.weeks + ' wks</div>' +
      '</div>' +
      '<div class="race-phase-focus">' + phase.focus + '</div>' +
    '</div>';
  });

  if (d.fuel_note) {
    html += '<div style="margin-top:8px;padding:8px 10px;background:rgba(255,149,0,.08);border:1px solid rgba(255,149,0,.2);border-radius:2px;font-size:.7rem;color:var(--muted2);line-height:1.7">' +
      '<span style="color:var(--orange);font-family:var(--mono);font-size:.6rem;text-transform:uppercase;letter-spacing:.08em">Fuel note</span><br>' +
      d.fuel_note + '</div>';
  }

  el.innerHTML = html;

  // Pre-fill form
  const nameInput = document.getElementById('raceNameInput');
  const dateInput = document.getElementById('raceDateInput');
  const distSelect = document.getElementById('raceDistSelect');
  if (nameInput) nameInput.value = r.name || '';
  if (dateInput) dateInput.value = r.date || '';
  if (distSelect) distSelect.value = r.distance || '5K';
}

async function saveRace() {
  const name = document.getElementById('raceNameInput').value.trim();
  const date = document.getElementById('raceDateInput').value;
  const dist = document.getElementById('raceDistSelect').value;
  if (!name || !date) return;
  await fetch('/api/race/plan', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({name, date, distance: dist}),
  });
  loadRacePlan();
}

// ── Shoe Tracker ──────────────────────────────────────────────────────────────

async function loadShoes() {
  try {
    const res = await fetch('/api/shoes');
    if (!res.ok) return;
    const d = await res.json();
    renderShoes(d.shoes || []);
  } catch(e) { console.error('shoes error', e); }
}

function renderShoes(shoes) {
  const el = document.getElementById('shoeList');
  if (!el) return;
  if (shoes.length === 0) {
    el.innerHTML = '<div style="color:var(--muted);font-size:.7rem">No shoes tracked yet. Add your first pair above.</div>';
    return;
  }

  el.innerHTML = shoes.map(function(shoe) {
    const pct   = Math.min(shoe.alert_pct, 100);
    const color = shoe.alert_status === 'ok' ? 'var(--green)' : shoe.alert_status === 'warning' ? 'var(--yellow)' : 'var(--red)';
    const statusMsg = shoe.alert_status === 'replace' ? '⚠ Replace soon' : shoe.alert_status === 'warning' ? '↑ Getting close' : '';

    return '<div class="shoe-card ' + shoe.alert_status + '">' +
      '<div style="display:flex;justify-content:space-between;align-items:flex-start">' +
        '<div>' +
          '<div style="font-weight:600;font-size:.85rem;margin-bottom:1px">' + esc(shoe.name) + '</div>' +
          '<div style="font-family:var(--mono);font-size:.62rem;color:var(--muted)">' +
            (shoe.source === 'strava' ? (shoe.last_used ? 'Last run ' + esc(shoe.last_used) : 'From Strava') : 'Added ' + esc(shoe.added)) + '</div>' +
        '</div>' +
        '<div style="display:flex;align-items:center;gap:8px">' +
          (statusMsg ? '<span style="font-size:.62rem;color:' + color + '">' + statusMsg + '</span>' : '') +
          (shoe.source === 'strava' ? '' : '<button onclick="deleteShoe(\'' + esc(shoe.id) + '\')" style="font-family:var(--mono);font-size:.6rem;color:var(--muted);background:none;border:1px solid var(--border);padding:1px 6px;border-radius:2px;cursor:pointer">remove</button>') +
        '</div>' +
      '</div>' +
      '<div class="shoe-progress"><div class="shoe-progress-fill" style="width:' + pct + '%;background:' + color + '"></div></div>' +
      '<div style="display:flex;justify-content:space-between;font-family:var(--mono);font-size:.62rem;color:var(--muted)">' +
        '<span>' + shoe.total_miles + ' mi total</span>' +
        '<span>' + shoe.alert_miles + ' mi alert</span>' +
      '</div>' +
    '</div>';
  }).join('');
}

async function addShoe() {
  const name  = document.getElementById('shoeNameInput').value.trim();
  const start = parseFloat(document.getElementById('shoeStartMiles').value) || 0;
  const alert = parseInt(document.getElementById('shoeAlertMiles').value) || 400;
  if (!name) return;
  await fetch('/api/shoes', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({name, start_miles: start, alert_miles: alert}),
  });
  document.getElementById('shoeNameInput').value = '';
  document.getElementById('shoeStartMiles').value = '0';
  loadShoes();
}

async function deleteShoe(id) {
  await fetch('/api/shoes?id=' + id, {method:'DELETE'});
  loadShoes();
}


load();

// Charts capture palette colors when drawn; redraw on theme change.
new MutationObserver(()=>location.reload()).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>{if(!document.documentElement.getAttribute('data-theme'))location.reload();});
