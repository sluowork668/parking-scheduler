'use strict';
const $ = id => document.getElementById(id);
const currency = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
const money = cents => currency.format(cents / 100);
const sum = (rows, key) => rows.reduce((n, r) => n + r[key], 0);
const date = day => new Date(day + 'T00:00:00Z');
const iso = d => d.toISOString().slice(0, 10);
const shift = (day, n) => iso(new Date(+date(day) + n * 86400000));
const label = (day, options = {month: 'short', day: 'numeric', year: 'numeric'}) =>
  date(day).toLocaleDateString('en-US', {...options, timeZone:'UTC'});
function node(tag, text = '', cls = '') {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  return el;
}
async function api(path, csv) {
  const res = await fetch('/api/' + path, csv === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({csv}),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || 'Request failed.');
  return data;
}
let today, receipts = [], selected = [], filtered = [], series = [];
let page = 0, sort = 'start', direction = -1, expanded = false, exact = '';
const size = 8;
function bounds() {
  const range = $('range').value;
  if (range === 'custom') return [$('from').value, $('to').value];
  if (range === 'month') return [today.slice(0, 7) + '-01', today];
  if (range === 'year') return [today.slice(0, 4) + '-01-01', today];
  if (range === 'all') return [receipts.at(-1)?.day || today, today];
  return [shift(today, 1 - Number(range)), today];
}
function render() {
  if (!today) return;
  const [first, last] = bounds();
  const invalid = !first || !last || first > last || last > today || first < '2000-01-01';
  $('problem').hidden = !invalid;
  $('problem').textContent = invalid ? 'Choose a valid date range ending today or earlier.' : '';
  selected = invalid ? [] : receipts.filter(r => r.day >= first && r.day <= last);
  const total = sum(selected, 'cents'), minutes = sum(selected, 'minutes');
  const month = receipts.filter(r => r.day.slice(0, 7) === today.slice(0, 7));
  $('coverage').textContent = invalid ? 'No range selected' : label(first) + ' – ' + label(last) +
    ' · ' + selected.length + ' sessions · ' + new Set(selected.map(r => r.zone)).size + ' zones';
  const metrics = [
    ['Total Spending', money(total)], ['This Month', money(sum(month, 'cents'))],
    ['Parking Sessions', selected.length], ['Parking Hours', (minutes / 60).toFixed(2)],
    ['Avg. per Session', selected.length ? money(total / selected.length) : '—'],
    ['Avg. per Hour', minutes ? money(total * 60 / minutes) : '—'],
  ];
  $('stats').replaceChildren(...metrics.map(([title, value]) => {
    const card = node('div', '', 'card metric');
    card.append(node('span', title), node('strong', value));
    if (title === 'This Month') {
      card.title = 'Current calendar month in New York, independent of the selected dates';
      card.append(node('span', label(today, {month:'short', year:'numeric'}), 'monthNote'));
    }
    return card;
  }));
  const parking = sum(selected, 'parking'), convenience = sum(selected, 'convenience');
  $('ringTotal').textContent = money(total);
  $('ring').style.background = total ? 'conic-gradient(#2459d9 ' + parking * 100 / total + '%, #f5a332 0)' : '';
  $('fees').replaceChildren(...[['Parking fees', parking],['Convenience fees', convenience]].map(([name, cents]) => {
    const line = node('div');
    line.append(node('b'), node('span', name), node('strong', money(cents)),
      node('em', total ? (100 * cents / total).toFixed(1) + '%' : '—'));
    return line;
  }));
  trend();
  zones();
  transactions();
}

function trend() {
  series = [];
  if (selected.length) {
    const [first,last] = bounds(), group = $('group').value;
    const bucket = d => group === 'month' ? d.slice(0,7) + '-01' :
      group === 'week' ? shift(d, -((date(d).getUTCDay()+6)%7)) : d;
    const totals = new Map();
    for (const r of selected) {
      const key = bucket(r.day);
      totals.set(key, (totals.get(key) || 0) + r.cents);
    }
    for (let d = bucket(first); d <= last;) {
      series.push({day:d, cents:totals.get(d) || 0});
      if (group === 'month') {
        const dt = date(d);
        dt.setUTCMonth(dt.getUTCMonth()+1);
        d = iso(dt);
      } else d = shift(d, group === 'week' ? 7 : 1);
    }
  }
  plot();
}
function plot() {
  const root = $('plot');
  root.replaceChildren();
  $('trendInfo').textContent = '';
  if (!series.length) {
    root.append(node('p','No paid sessions in this range.', 'empty'));
    return;
  }
  const width = root.clientWidth, height = root.clientHeight;
  const left = 51, right = width - 27, bottom = height - 27;
  const peak = Math.max(...series.map(r => r.cents));
  const step = Math.max(25, Math.ceil(peak / 400) * 100);
  const x = i => series.length === 1 ? (left+right)/2 : left + (right-left)*i/(series.length-1);
  const y = n => bottom - (bottom-12)*n/(step*4);
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  function shape(tag, attrs, parent=svg) {
    const e = document.createElementNS(svg.namespaceURI, tag);
    for (const [key,val] of Object.entries(attrs)) e.setAttribute(key,val);
    parent.append(e);
    return e;
  }
  const gradient = shape('linearGradient',{id:'area',x1:0,x2:0,y1:0,y2:1},shape('defs',{}));
  shape('stop',{offset:0,'stop-color':'#699cff','stop-opacity':.38},gradient);
  shape('stop',{offset:1,'stop-color':'#699cff','stop-opacity':.04},gradient);
  for (let i=0; i<=4; i++) {
    shape('line',{x1:left,x2:right,y1:y(i*step),y2:y(i*step),stroke:'#e1e8f4'});
    shape('text',{x:left-9,y:y(i*step)+4,'text-anchor':'end'}).textContent='$'+i*step/100;
  }
  const ticks = Math.min(series.length, Math.max(2, Math.floor((right-left)/76)));
  const monthly = $('group').value === 'month';
  for (let i=0; i<ticks; i++) {
    const idx = ticks===1 ? 0 : Math.round(i*(series.length-1)/(ticks-1));
    shape('text',{x:x(idx),y:height-4,'text-anchor':'middle'}).textContent=
      label(series[idx].day,monthly ? {month:'short',year:'2-digit'} : {month:'short',day:'numeric'});
  }
  const line = series.map((r,i)=>x(i)+','+y(r.cents)).join(' ');
  shape('polygon',{points:x(0)+','+bottom+' '+line+' '+x(series.length-1)+','+bottom,fill:'url(#area)'});
  shape('polyline',{points:line,fill:'none',stroke:'#2459d9','stroke-width':2.5,'stroke-linejoin':'round'});
  if (series.length < 45) series.forEach((r,i)=>shape('circle',{cx:x(i),cy:y(r.cents),r:3,fill:'white',stroke:'#2459d9','stroke-width':2}));
  const marker = shape('circle',{r:5,fill:'#2459d9',stroke:'white','stroke-width':2});
  let index = series.findIndex(r=>r.cents===peak);
  const mean = money(sum(series, 'cents') / series.length);
  const unit = {month:'month', week:'week', day:'day'}[$('group').value];
  function show(i, prefix='') {
    index=Math.max(0,Math.min(series.length-1,i));
    const r=series[index];
    marker.setAttribute('cx',x(index));
    marker.setAttribute('cy',y(r.cents));
    $('trendInfo').textContent=prefix+($('group').value==='week'?'Week of ':'')+
      (monthly ? label(r.day,{month:'long',year:'numeric'}) : label(r.day))+' · '+money(r.cents);
    if (series.length > 1) {
      const previous = series[index-1]?.cents;
      const delta = previous ? (r.cents-previous)*100/previous : null;
      const change = delta === null ? '' : ' · '+(delta>0?'+':'')+delta.toFixed(1)+'% vs prior '+unit;
      $('trendInfo').textContent += change+' · Avg. '+mean+'/'+unit;
    }
  }
  svg.setAttribute('tabindex','0');
  svg.setAttribute('aria-label','Spending by period. Use left and right arrows to inspect values.');
  svg.onpointermove=e=>show(Math.round((e.clientX-svg.getBoundingClientRect().left-left)/(right-left)*(series.length-1)));
  svg.onkeydown=e=>{
    if (['ArrowLeft','ArrowRight'].includes(e.key)) { e.preventDefault(); show(index+(e.key==='ArrowLeft'?-1:1)); }
  };
  show(index,'Peak · ');
  root.append(svg);
}
new ResizeObserver(plot).observe($('plot'));

function zones() {
  const totals = new Map();
  for (const r of selected) {
    const z = totals.get(r.zone) || {zone:r.zone, name:'', cents:0, visits:0};
    z.name ||= r.name;
    z.cents += r.cents;
    z.visits++;
    totals.set(r.zone,z);
  }
  const ranked = [...totals.values()].sort((a,b)=>b.cents-a.cents);
  $('allZones').hidden = ranked.length<=6;
  $('allZones').textContent = expanded ? 'Show less' : 'Show all';
  $('zones').replaceChildren(...ranked.slice(0,expanded ? ranked.length : 6).map(z=>{
    const button=node('button','','zone'), line=node('div','','line'), bar=node('div','','bar');
    line.append(node('span','Zone '+z.zone), node('strong',money(z.cents)));
    const fill = node('div');
    fill.style.width = (100*z.cents/ranked[0].cents)+'%';
    bar.append(fill);
    button.append(line,node('span', [z.name,z.visits+(z.visits===1?' visit':' visits')].filter(Boolean).join(' · '),'zone-name'),bar);
    button.setAttribute('aria-pressed',String(exact===z.zone));
    button.onclick=()=>{
      exact = exact===z.zone ? '' : z.zone;
      $('search').value=exact;
      zones();
      transactions();
      if (innerWidth<=880) document.querySelector('.history').scrollIntoView();
    };
    return button;
  }));
  if (!ranked.length) $('zones').append(node('p','No zones in this range.'));
}

function transactions(reset=true) {
  if (reset) page = 0;
  const query = $('search').value.trim().toLowerCase();
  filtered = selected.filter(r=>exact ? r.zone===exact : (r.zone+' '+r.name).toLowerCase().includes(query));
  filtered.sort((a,b)=>direction*(sort==='start' ? Date.parse(a.start)-Date.parse(b.start) : a.cents-b.cents));
  const pages = Math.max(1,Math.ceil(filtered.length/size));
  page = Math.min(pages-1,Math.max(0,page));
  $('count').textContent=filtered.length+' transactions · '+money(sum(filtered,'cents'))+' · '+sum(filtered,'minutes')+' min';
  if (exact && filtered.length) {
    $('count').textContent += ' · Avg. '+money(sum(filtered,'cents')/filtered.length)+
      ' · Last visit '+label(selected.find(r=>r.zone===exact).day);
  }
  $('export').disabled=!filtered.length;
  $('pages').textContent=(page+1)+' / '+pages;
  $('prev').disabled=page===0;
  $('next').disabled=page>=pages-1;
  $('transactions').replaceChildren(...filtered.slice(page*size,(page+1)*size).map(r=>{
    const tr=node('tr'),when=node('td',label(r.day)),zone=node('td',r.zone);
    const loc=node('span',r.name||'—');
    loc.title=r.name;
    zone.append(loc);
    when.append(node('span',formatTime(r.start)+' · '+r.source));
    tr.append(when,zone,node('td',r.minutes+' min'),node('td',money(r.parking)),node('td',money(r.convenience)),node('td',money(r.cents)));
    return tr;
  }));
}
function formatTime(value) {
  return new Date(value).toLocaleTimeString('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'});
}
$('allZones').onclick=()=>{expanded=!expanded; zones();};
$('search').oninput=()=>{exact=''; zones(); transactions();};
$('prev').onclick=()=>{page--;transactions(false);};
$('next').onclick=()=>{page++;transactions(false);};
for (const [id,field] of [['sortDate','start'],['sortTotal','cents']]) {
  $(id).onclick=()=>{
    direction=sort===field ? -direction : -1;
    sort=field;
    $('sortDate').textContent='Date '+(sort==='start' ? direction===1?'↑':'↓' : '↕');
    $('sortTotal').textContent='Total '+(sort==='cents' ? direction===1?'↑':'↓' : '↕');
    transactions();
  };
}
$('group').onchange=trend;
$('range').onchange=()=>{
  $('customDates').hidden=$('range').value!=='custom';
  $('group').value=({'7':'day','30':'day','90':'week',month:'day'})[$('range').value]||'month';
  exact=$('search').value='';
  render();
};
$('from').onchange=$('to').onchange=render;

function download(rows) {
  const fields = ['Transaction ID','Start','Zone','Location','Minutes','Parking Fee','Convenience Fee','Total'];
  const values = rows.map(r => [r.token, r.start, r.zone, r.name, r.minutes,
    ...[r.parking, r.convenience, r.cents].map(c => (c / 100).toFixed(2))]);
  const csv = [fields,...values].map(cols=>cols.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(',')).join('\r\n');
  const a = node('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff',csv], {type:'text/csv;charset=utf-8'}));
  a.download = rows.length ? 'parking-'+today+'.csv' : 'parking-template.csv';
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),5000);
}
$('export').onclick=()=>download(filtered);
$('template').onclick=()=>download([]);
let pending = null, uploadId = 0;
$('importOpen').onclick=()=>{
  uploadId++;
  pending=null;
  $('file').value='';
  $('confirmImport').disabled=true;
  $('previewImport').textContent='';
  $('importDialog').showModal();
};
$('close').onclick=()=>$('importDialog').close();
$('file').onchange=async()=>{
  const file=$('file').files[0], id=++uploadId;
  $('confirmImport').disabled=true;
  pending=null;
  if (!file) return;
  $('previewImport').textContent='Checking transactions…';
  try {
    if (file.size > 3000000) throw new Error('Choose a CSV smaller than 3 MB.');
    const text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
    const result=await api('history/preview',text);
    if (id!==uploadId) return;
    $('previewImport').textContent=result.added+' new · '+money(result.cents)+' · '+result.duplicates+' duplicates skipped';
    pending=text;
    $('confirmImport').disabled=!result.added;
  } catch (e) {
    if (id===uploadId) $('previewImport').textContent=e.message;
  }
};
$('confirmImport').onclick=async()=>{
  if (!pending) return;
  $('confirmImport').disabled=$('file').disabled=true;
  try {
    const result=await api('history/import',pending);
    pending=null;
    $('previewImport').textContent='Imported '+result.added+' transactions. '+result.duplicates+' duplicates skipped.';
    await load();
  } catch(e) {
    $('previewImport').textContent=e.message;
  } finally {
    $('file').disabled=false;
  }
};
let syncing = false, syncNote = '';
$('sync').onclick = async () => {
  syncing = $('sync').disabled = true;
  $('syncState').textContent = 'Reading Passport history on this Mac…';
  try {
    const result = await api('history/sync', '');
    syncNote = result.added+' new · '+result.duplicates+' already saved · ';
  } catch (error) {
    syncNote = error.message+' ';
  } finally {
    syncing = false;
    await load();
  }
};

async function load() {
  try {
    const data=await api('analytics');
    const firstLoad=!today;
    today=data.today;
    $('sync').hidden=$('importOpen').hidden=Boolean(data.remote);
    if (!syncing) {
      $('sync').disabled=false;
      $('syncState').textContent=syncNote+(data.lastSync ? 'Last synced '+new Date(data.lastSync).toLocaleString('en-US',{timeZone:'America/New_York'})+' ET' : 'No previous Passport sync');
    }
    receipts=data.receipts.map(r=>({...r,day:r.start.slice(0,10)}));
    $('from').max=$('to').max=today;
    if (firstLoad) {
      $('from').value=receipts.at(-1)?.day||today;
      $('to').value=today;
    }
    document.body.classList.toggle('remote', Boolean(data.remote));
    $('connection').textContent=data.remote ? 'Private remote' : 'Local analytics';
    document.querySelector('.local').classList.remove('offline');
    render();
  } catch {
    $('connection').textContent='Disconnected';
    document.querySelector('.local').classList.add('offline');
    $('problem').hidden=false;
    $('problem').textContent='Could not refresh spending. Check the dashboard service.';
    $('export').disabled=true;
  }
}
document.addEventListener('visibilitychange',()=>{if (!document.hidden) load();});
load();
