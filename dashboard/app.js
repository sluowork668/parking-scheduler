'use strict';
const $ = (id) => document.getElementById(id);
const form = $('form'),
  detail = $('detail');
let tasks = [],
  filter = 'all',
  selected,
  initialized = false,
  timer,
  version = 0;
const active = (task) => ['pending', 'running'].includes(task.status);
const format = (task, opts, value = task.scheduled) =>
  new Date(value).toLocaleString('en-US', { timeZone: task.timezone, ...opts });
const clock = { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' };
const stamp = { month: 'short', day: 'numeric', year: 'numeric', ...clock };

async function api(path, data) {
  const response = await fetch(
    '/api/' + path,
    data
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        }
      : {},
  );
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Refresh the dashboard and try again.');
  return result;
}

function toast(message) {
  clearTimeout(timer);
  $('toast').textContent = message;
  $('toast').hidden = false;
  timer = setTimeout(() => ($('toast').hidden = true), 3500);
}

function element(tag, text, cls = '') {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = text;
  return el;
}

function status(task) {
  if (task.note?.startsWith('DAILY_LIMIT_REACHED:')) return 'Daily limit reached';
  if (task.note?.startsWith('PARKING_NOT_ALLOWED:')) return 'Parking not allowed';
  if (task.autoPay && task.note?.startsWith('PAYMENT_UNKNOWN:')) return 'Check Passport';
  if (task.autoPay && task.note?.startsWith('PAID:')) return 'Paid';
  if (task.status === 'succeeded') {
    if (task.executor === 'dry_run') return 'Dry run';
    if (task.note?.startsWith('PAYMENT_NOT_REQUIRED:')) return 'No fee now';
    if (task.note?.startsWith('PREPARED:')) return 'Prepared';
    return 'Completed';
  }
  return task.status[0].toUpperCase() + task.status.slice(1);
}

const weekdays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
function rule(days) {
  if (!days) return 'Never';
  if (days === '0123456') return 'Every day';
  if (days === '01234') return 'Every weekday';
  if (days.length === 1) return 'Every ' + weekdays[days];
  return 'Weekly · ' + [...days].map((i) => weekdays[i].slice(0, 3)).join(', ');
}

function chosenDays() {
  return Array.from($('days').querySelectorAll('[aria-pressed=true]'), (b) => b.dataset.day).join(
    '',
  );
}

function dateHint() {
  const day = $('date').value;
  const diff = (Date.parse(day) - Date.parse(serverState?.today)) / 86400000;
  $('dateHint').textContent = diff === 0 ? 'Today · ' : diff === 1 ? 'Tomorrow · ' : '';
}

function preview() {
  dateHint();
  const pattern = $('repeat').value;
  const start = new Date($('date').value + 'T12:00:00Z');
  const firstDay = (start.getUTCDay() + 6) % 7;
  $('weekly').textContent = weekdays[firstDay]
    ? 'Every week on ' + weekdays[firstDay]
    : 'Every week';
  $('week').hidden = pattern !== 'custom';
  $('preview').hidden = pattern === 'never';
  if (pattern === 'never' || !weekdays[firstDay]) {
    $('preview').textContent = '';
    return;
  }
  const days = {
    daily: '0123456',
    weekdays: '01234',
    weekly: String(firstDay),
    saturday: '5',
    custom: chosenDays(),
  }[pattern];
  if (!days) {
    $('preview').textContent = 'Choose one or more days.';
    return;
  }
  const dates = [];
  // In New York the 02:00 hour is missing on the spring transition.
  const easternHour = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/New_York',
    hour: '2-digit',
    hourCycle: 'h23',
  });
  for (let i = 0; dates.length < 3 && i < 28; i++) {
    const gap =
      $('time').value.startsWith('02:') &&
      easternHour.format(start.getTime() - 5 * 3600000) !== '02';
    if (days.includes(String((firstDay + i) % 7)) && (!gap || dates.length === 0)) {
      dates.push(
        start.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }),
      );
    }
    start.setUTCDate(start.getUTCDate() + 1);
  }
  $('preview').textContent = 'Next dates: ' + dates.join(' · ') + '. Repeats until stopped.';
}

weekdays.forEach((day, i) => {
  const b = element('button', day.slice(0, 3));
  b.type = 'button';
  b.dataset.day = i;
  b.setAttribute('aria-label', day);
  b.setAttribute('aria-pressed', 'false');
  b.onclick = () => {
    b.setAttribute('aria-pressed', b.getAttribute('aria-pressed') !== 'true');
    preview();
  };
  $('days').append(b);
});
$('repeat').onchange = preview;

function updateStats() {
  const completed = tasks.filter((t) => t.status === 'succeeded');
  const finished = tasks.filter((t) =>
    t.autoPay && ['succeeded', 'failed'].includes(t.status)
    && !t.note?.startsWith('PAYMENT_NOT_REQUIRED:'));
  const successes = finished.filter((t) => t.status === 'succeeded' && t.note?.startsWith('PAID:')).length;
  const attempts = finished.length;
  $('totalCount').textContent = tasks.length;
  $('completedCount').textContent = completed.length;
  $('upcomingCount').textContent = tasks.filter((t) => t.status === 'pending').length;
  $('successRate').textContent = attempts
    ? (successes / attempts).toLocaleString('en-US', { style: 'percent', maximumFractionDigits: 1 })
    : '—';
  $('successRate').title = attempts
    ? successes + ' of ' + attempts + ' Auto Pay tasks paid (excludes free stays)'
    : 'No finished Auto Pay tasks requiring payment';
}

function render() {
  const upcoming = tasks.filter(active);
  const history = tasks.filter((t) => !active(t)).reverse();
  const list =
    filter === 'all' ? upcoming.concat(history) : filter === 'history' ? history : upcoming;
  const rows = list.map((task) => {
    const button = element('button', '', 'row');
    const day = element('span', format(task, { day: '2-digit' }), 'day');
    day.prepend(element('span', format(task, { month: 'short' }).toUpperCase()));
    const info = element('span', 'Zone ' + task.zone, 'info');
    info.append(
      element('span', format(task, clock) + ' · ' + task.minutes + ' min'),
      element('span', task.vehicle),
    );
    if (task.autoPay)
      info.append(element('span', 'Auto Pay · ' + dollars(task.maxCharge) + ' max', 'recurrence'));
    if (task.repeatDays) info.append(element('span', rule(task.repeatDays), 'recurrence'));
    button.append(day, info, element('span', status(task), 'badge ' + task.status));
    button.onclick = () => show(task);
    return button;
  });
  if (!rows.length)
    rows.push(
      element(
        'p',
        filter === 'history' ? 'No past tasks yet.' : 'No tasks scheduled yet.',
        'empty',
      ),
    );
  $('tasks').replaceChildren(...rows);
  document
    .querySelectorAll('nav button')
    .forEach((b) => b.setAttribute('aria-pressed', b.dataset.filter === filter));
}

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const dollars = (cents) => usd.format(cents / 100);
let paymentData,
  paymentView = 'payments';
const outcomes = {
  paid: ['Paid', 'succeeded'],
  not_charged: ['Not charged', ''],
  success: ['Succeeded', 'succeeded'],
  unknown: ['Unknown', 'uncertain'],
  declined: ['Declined', 'failed'],
  blocked: ['Blocked', ''],
  failed: ['Failed', 'failed'],
};

function renderPayments() {
  const list = $('paymentRows');
  const simulated = paymentView === 'simulations';
  document.querySelectorAll('[data-view]').forEach((button) => {
    button.setAttribute('aria-pressed', button.dataset.view === paymentView);
  });
  if (!paymentData) {
    $('paidTotal').textContent = '—';
    $('simulationCount').textContent = '';
    $('paymentHint').textContent = '';
    list.textContent = 'Payment history unavailable. Refresh to try again.';
    return;
  }
  $('paidTotal').textContent = dollars(paymentData.paidCents);
  $('simulationCount').textContent = paymentData.simulations.length;
  const records = paymentData[paymentView];
  $('paymentHint').textContent = simulated
    ? 'Offline simulations only. No money was charged.'
    : records.some((item) => item.outcome === 'unknown')
      ? 'Payment status unknown. Check Passport before another attempt. Totals include local receipts and imported history.'
      : 'Totals include local receipts and imported history.';
  if (!records.length) {
    list.replaceChildren(
      element('p', simulated ? 'No saved simulations yet.' : 'No confirmed payments yet.', 'empty'),
    );
    return;
  }
  const rows = records.map((item) => {
    const row = element('details', '', 'payment-entry');
    const summary = element('summary', '');
    const zone = item.zone ? 'Zone ' + item.zone : 'Zone unavailable';
    const info = element('span', '', 'info');
    info.append(element('b', item.scenario ? zone + ' · ' + item.scenario : zone));
    const when = item.recordedAt
      ? format({ timezone: 'America/New_York' }, stamp, item.recordedAt)
      : 'Time unavailable';
    info.append(element('span', when));
    const [label, cls] = outcomes[item.outcome] || outcomes.unknown;
    summary.append(
      info,
      element('span', label, 'badge ' + cls),
      element('strong', dollars(item.cents)),
    );
    const breakdown = element('div', '', 'breakdown');
    const fields = [
      ['Duration', item.minutes + ' min'],
      ['Parking fee', item.parking == null ? '—' : dollars(item.parking)],
      ['Convenience fee', item.convenience == null ? '—' : dollars(item.convenience)],
      [item.outcome === 'paid' ? 'Total paid' : 'Quoted total', dollars(item.cents)],
    ];
    if (item.imported) fields.push(['Source', 'Imported history']);
    if (simulated || item.maxCharge != null)
      fields.push(['Maximum charge', item.maxCharge == null ? 'Not set' : dollars(item.maxCharge)]);
    for (const [key, value] of fields) {
      const line = element('div', '', 'line');
      line.append(element('span', key), element('strong', value));
      breakdown.append(line);
    }
    if (item.outcome === 'unknown')
      breakdown.append(element('p', 'No conclusive result. Automatic retry is blocked.'));
    row.append(summary, breakdown);
    return row;
  });
  list.replaceChildren(...rows);
}

let serverState, submitting = false;
const monthKey = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', year: 'numeric', month: '2-digit',
});

let receiptClock = 0, timers = [];
const stayTime = new Intl.DateTimeFormat('en-US', {
  timeZone:'America/New_York', month:'short', day:'numeric', ...clock,
});

function tickStays() {
  const now = receiptClock + performance.now();
  for (const {end, duration, remaining, progress} of timers) {
    const seconds = Math.ceil((end-now)/1000);
    if (seconds <= 0) return showStays(now);
    const pad = n => String(n).padStart(2,'0');
    remaining.textContent = [Math.floor(seconds/3600), Math.floor(seconds/60)%60, seconds%60]
      .map(pad).join(':')+' left';
    remaining.classList.toggle('ending', seconds <= 600);
    progress.value = Math.max(0, end-now)/duration;
  }
}

function showStays(now) {
  timers = [];
  $('stays').replaceChildren();
  const state = $('activeStatus');
  if (!paymentData || !Number.isFinite(now)) {
    state.textContent = 'Status unavailable · Check Passport';
    return;
  }
  for (const row of paymentData.payments) {
    if (row.outcome !== 'paid' || (row.imported && !row.synced)) continue;
    // Passport displays start and end times to the minute.
    const start = Math.floor(Date.parse(row.recordedAt)/60000)*60000;
    const duration = row.minutes*60000, end = start+duration;
    if (!(start <= now && now < end)) continue;
    const stay = element('div','','stay');
    const head = element('div','','status-heading');
    const remaining = element('strong','','remaining');
    const progress = element('progress','');
    progress.setAttribute('aria-label','Time remaining for Zone '+row.zone);
    head.append(element('strong','Zone '+row.zone+' · '+dollars(row.cents)),remaining);
    stay.append(head, progress, element('small',stayTime.format(start)+' – '+stayTime.format(end)+
      (row.synced ? ' · Synced history' : ' · Local receipt')));
    $('stays').append(stay);
    timers.push({end,duration,remaining,progress});
  }
  state.textContent = paymentData.payments.some(r=>r.outcome==='unknown')
    ? 'Payment unresolved · Check Passport'
    : timers.length ? 'Estimated from receipts · Check Passport for changes'
    : 'No active stay in saved receipts';
  if (timers.length) tickStays();
}
setInterval(() => { if (!document.hidden && timers.length) tickStays(); }, 1000);

function updateSpending() {
  const now = Date.parse(serverState?.checkedAt);
  receiptClock = now-performance.now();
  showStays(now);
  $('totalSpent').textContent = paymentData ? dollars(paymentData.paidCents) : '—';
  if (!serverState || !paymentData) {
    $('monthSpent').textContent = '—';
    return;
  }
  const month = monthKey.format(new Date(serverState.checkedAt));
  const cents = paymentData.payments
    .filter((p) => p.outcome === 'paid' && monthKey.format(new Date(p.recordedAt)) === month)
    .reduce((sum, p) => sum + p.cents, 0);
  $('monthSpent').textContent = dollars(cents);
}

function updateStatus() {
  function showCheck(id, ok, label) {
    $(id).textContent = label;
    $(id).className = ok ? 'ready' : 'attention';
  }
  const online = serverState?.schedulerOnline;
  const unresolved = paymentData?.payments.some((p) => p.outcome === 'unknown');
  const available = serverState?.autoPayAvailable && paymentData && !unresolved;
  $('checkedAt').textContent = serverState
    ? 'Updated ' + new Date(serverState.checkedAt).toLocaleTimeString('en-US', {
        timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit', second: '2-digit' }) + ' ET'
    : 'Disconnected';
  showCheck('schedulerStatus', online, online ? 'Scheduler online' : 'Scheduler unavailable');
  showCheck('autoStatus', available, available ? 'Auto Pay available' : 'Auto Pay unavailable');
  showCheck('macStatus', serverState, serverState ? 'Mac awake' : 'Mac status unknown');
  showCheck('networkStatus', navigator.onLine, navigator.onLine ? 'Network online' : 'Network offline');
  showCheck('ledgerStatus', paymentData && !unresolved,
    !paymentData ? 'Payments unavailable' : unresolved ? 'Check Passport' : 'No unresolved payments');
  $('paymentMode').disabled = submitting || !serverState;
  $('paymentMode').options[0].disabled = !available;
  $('save').disabled = submitting || !serverState || (autoPay && !available);
  $('save').textContent = !autoPay ? '+ Schedule dry run' : available
    ? submitting ? 'Reviewing…' : 'Review Auto Pay task' : unresolved ? 'Check Passport before scheduling' : 'Auto Pay unavailable';
}
window.addEventListener('online', updateStatus);
window.addEventListener('offline', updateStatus);

document.querySelectorAll('[data-view]').forEach((button) => {
  button.onclick = () => {
    paymentView = button.dataset.view;
    renderPayments();
  };
});

async function load(manual = false) {
  const current = ++version;
  try {
    const [data, payments] = await Promise.all([
      api('tasks'), api('payment-history').catch(() => null),
    ]);
    if (current !== version) return;
    document.body.classList.toggle('remote', Boolean(data.remote));
    $('connection').textContent = data.remote ? 'Private remote' : data.background ? 'Background service' : 'Local dashboard';
    document.querySelector('.local').classList.remove('offline');
    serverState = data;
    $('passkeySetup').hidden = !data.remote;
    if (JSON.stringify(paymentData) !== JSON.stringify(payments)) {
      paymentData = payments;
      renderPayments();
    }
    updateSpending();
    if (!initialized) setMode(!data.remote && data.autoPayAvailable);
    updateStatus();
    $('date').min = data.today;
    dateHint();
    const date = new Date(data.today + 'T12:00:00Z');
    $('today').textContent = date.toLocaleDateString('en-US', {
      dateStyle: 'full',
      timeZone: 'UTC',
    });
    if (!initialized) {
      if (data.hour >= 8) date.setUTCDate(date.getUTCDate() + 1);
      $('date').value = date.toISOString().slice(0, 10);
      preview();
      $('zone').value = data.tasks.at(-1)?.zone || '6840';
    }
    if (!initialized || manual || JSON.stringify(tasks) !== JSON.stringify(data.tasks)) {
      tasks = data.tasks;
      updateStats();
      for (const key of ['zone', 'vehicle']) {
        const values = new Set(tasks.map((t) => t[key]));
        $(key + 's').replaceChildren(...Array.from(values, (v) => new Option(v, v)));
      }
      render();
      if (detail.open) {
        const updated = tasks.find((t) => t.id === selected.id);
        if (updated) show(updated);
        else detail.close();
      }
    }
    initialized = true;
    refreshPower();
    if (manual) toast('Tasks refreshed.');
  } catch {
    if (current !== version) return;
    serverState = paymentData = null;
    displayPower(null);
    renderPayments();
    updateSpending();
    updateStatus();
    $('connection').textContent = 'Disconnected';
    document.querySelector('.local').classList.add('offline');
    if (manual || !initialized) toast('Cannot load tasks. Check the local server.');
  }
}

let activityRequest = 0;
async function loadActivity(task) {
  const request = ++activityRequest;
  try {
    const { events, status } = await api('activity/' + encodeURIComponent(task.id));
    if (request !== activityRequest || !detail.open) return;
    if (status !== task.status) {
      await load();
      return;
    }
    const items = events.map((event) => {
      const item = element('li', '', event.kind);
      const time = element('time', 'Time unavailable');
      if (event.at) {
        time.dateTime = event.at;
        time.textContent = format(
          task,
          {
            month: 'short',
            day: 'numeric',
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
            hourCycle: 'h23',
            timeZoneName: 'short',
          },
          event.at,
        );
        time.title = format(task, { ...stamp, second: '2-digit' }, event.at);
      }
      item.append(element('span', event.label), time);
      return item;
    });
    $('timeline').replaceChildren(...items);
  } catch {
    if (request === activityRequest)
      $('timeline').textContent = 'Activity unavailable. Reopen this task to try again.';
  }
}

setInterval(() => {
  if (detail.open && !document.hidden && active(selected)) loadActivity(selected);
}, 3000);

function safetyText(task) {
  if (task.note?.startsWith('DAILY_LIMIT_REACHED:'))
    return 'Passport reports that today’s parking limit has been reached. No payment submitted.';
  if (task.note?.startsWith('PARKING_NOT_ALLOWED:'))
    return 'Check parking restrictions in Passport. No payment submitted.';
  if (task.status === 'canceled') return 'Canceled before execution. No price check was performed.';
  if (task.autoPay) {
    if (task.note?.startsWith('PAID:')) return 'Active session and receipt verified.';
    if (task.note?.startsWith('PAYMENT_UNKNOWN:'))
      return 'Check Passport before any other attempt. No automatic retry.';
    if (task.status === 'failed') return 'Stopped before payment.';
    if (task.note?.startsWith('PAYMENT_NOT_REQUIRED:'))
      return 'No payment required. No session started.';
    return 'One real payment authorized up to ' + dollars(task.maxCharge) + ' including fees.';
  }
  if (task.executor === 'dry_run' || !task.executor)
    return 'Simulation only. No live price or active session check.';
  if (task.status === 'running') return 'Checking Passport. The agent will stop before payment.';
  if (task.note?.startsWith('PAYMENT_NOT_REQUIRED:'))
    return 'No payment required right now. Check local parking restrictions.';
  if (task.status === 'failed')
    return 'Preparation stopped. Check the result above before trying again.';
  return 'Preparation complete. No parking session was started or payment made.';
}

function show(task) {
  if (!detail.open || selected.id !== task.id) {
    $('timeline').textContent = 'Loading activity…';
    detail.scrollTop = 0;
  }
  selected = task;
  $('logMode').textContent = task.autoPay
    ? 'Auto Pay'
    : task.executor === 'dry_run'
      ? 'Dry run'
      : task.executor === 'browser'
        ? 'Browser'
        : status(task);
  loadActivity(task);
  const fields = [
    ['Status', status(task)],
    ['Zone', task.zone],
    ['Vehicle', task.vehicle],
    ['Scheduled', format(task, stamp)],
    ['Duration', task.minutes + ' min'],
  ];
  if (task.keepAwake) fields.push(['Keep Mac Awake', 'Requested for this occurrence']);
  if (task.repeatDays) fields.push(['Repeat', rule(task.repeatDays)]);
  if (task.started) fields.push(['Started', format(task, stamp, task.started)]);
  fields.push([
    'Maximum charge',
    task.maxCharge == null ? 'Not set' : '$' + (task.maxCharge / 100).toFixed(2),
  ]);
  $('safetyMode').textContent = task.autoPay ? 'Auto Pay' : 'Payment disabled';
  $('safetyText').textContent = safetyText(task);
  detail
    .querySelector('dl')
    .replaceChildren(...fields.flatMap(([k, v]) => [element('dt', k), element('dd', v)]));
  $('note').textContent =
    task.note ||
    {
      pending: task.autoPay
        ? 'Keep the dashboard server running and the Mac awake. You can close the browser tab.'
        : 'The local scheduler runs a simulation. It will not start parking or make a payment.',
      running: 'This task is in progress.',
      canceled: 'This task was canceled before it ran.',
    }[task.status] ||
    'No execution note available.';
  $('warning').hidden = true;
  $('cancel').hidden = task.status !== 'pending';
  $('cancel').textContent = task.repeatDays ? 'Skip once' : 'Cancel task';
  $('stop').hidden = !task.repeatDays || task.status !== 'pending';
  $('stop').textContent = 'Stop series';
  confirmation = null;
  if (!detail.open) detail.showModal();
}

$('close').onclick = () => detail.close();
let confirmation = null;
$('cancel').onclick = () => cancelTask(false);
$('stop').onclick = () => cancelTask(true);
async function cancelTask(series) {
  if (confirmation !== series) {
    confirmation = series;
    $('cancel').textContent = series
      ? 'Skip once'
      : selected.repeatDays
        ? 'Confirm skip'
        : 'Confirm cancellation';
    $('stop').textContent = series ? 'Confirm stop' : 'Stop series';
    $('warning').hidden = false;
    $('warning').textContent = series
      ? 'Cancel this and all future occurrences? Past results will stay in History.'
      : selected.repeatDays
        ? 'Skip only this date? The series will continue.'
        : 'Cancel this task?';
    return;
  }
  $('cancel').disabled = $('stop').disabled = true;
  try {
    await api('cancel', { id: selected.id, scope: series ? 'series' : 'once' });
    detail.close();
    toast(
      series ? 'Series stopped.' : selected.repeatDays ? 'Occurrence skipped.' : 'Task canceled.',
    );
    await load();
  } catch (e) {
    $('warning').hidden = false;
    $('warning').textContent = e.message;
  } finally {
    $('cancel').disabled = $('stop').disabled = false;
  }
}

function duration(value) {
  const custom = !['30', '60', '120'].includes(value);
  document
    .querySelectorAll('[data-min]')
    .forEach((b) => b.setAttribute('aria-pressed', b.dataset.min === (custom ? '' : value)));
  $('custom').hidden = !custom;
  $('minutes').value = value;
  if (!value) $('minutes').focus();
}
$('reuse').onclick = () => {
  detail.close();
  setMode(false);
  resetAwake();
  $('zone').value = selected.zone;
  $('vehicle').value = selected.vehicle;
  duration(String(selected.minutes));
  $('maxCharge').value = selected.maxCharge == null ? '' : (selected.maxCharge / 100).toFixed(2);
  form.querySelector('.safety').open = selected.maxCharge != null;
  chargeSummary();
  $('repeat').value = 'never';
  preview();
  $('error').hidden = true;
  $('date').focus();
  toast('Details copied. Check the date and time before scheduling.');
};
document.querySelectorAll('[data-min]').forEach((b) => (b.onclick = () => duration(b.dataset.min)));
document.querySelectorAll('nav button').forEach(
  (b) =>
    (b.onclick = () => {
      filter = b.dataset.filter;
      render();
    }),
);
for (const id of ['date', 'time'])
  $(id).oninput = () => {
    preview();
    $('foldLabel').hidden = true;
    $('fold').value = '';
  };
let autoPay = false;
function setMode(enabled) {
  autoPay = enabled;
  $('paymentMode').value = enabled ? 'auto_pay' : 'dry_run';
  $('maxCharge').required = enabled;
  $('maxCharge').placeholder = enabled ? 'Required, e.g. 5.00' : 'Optional, e.g. 12.50';
  $('repeat').disabled = enabled;
  if (enabled) {
    $('repeat').value = 'never';
    preview();
    form.querySelector('.safety').open = true;
  }
  $('modeHint').textContent = enabled
    ? serverState?.remote ? 'Review one payment and authorize on this device with a passkey.' : 'One-time payment. Choose Dry Run to repeat a task.'
    : 'Simulation only. No parking session or payment.';
  $('limitHint').textContent = enabled
    ? serverState?.remote ? 'Includes all fees. There is no second prompt at execution.'
    : 'Includes all fees. Authorize once on the Mac. No second prompt at the scheduled time.'
    : 'Optional per task. Dry runs skip price checks.';
  updateStatus();
}
$('paymentMode').onchange = () => setMode($('paymentMode').value === 'auto_pay');
function passkeyOptions(options) {
  const bytes = value => Uint8Array.from(atob(value.replace(/-/g,'+').replace(/_/g,'/')), c=>c.charCodeAt(0));
  options.challenge = bytes(options.challenge);
  if (options.user) options.user.id = bytes(options.user.id);
  for (const entry of options.allowCredentials || []) entry.id = bytes(entry.id);
  return options;
}

function serializeKey(key) {
  const encode = buf => btoa(String.fromCharCode(...new Uint8Array(buf)))
    .replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
  const response = {};
  for (const field of ['clientDataJSON','attestationObject','authenticatorData','signature','userHandle']) {
    if (key.response[field]) response[field] = encode(key.response[field]);
  }
  return JSON.stringify({id:key.id, rawId:encode(key.rawId), type:key.type, response});
}

async function phoneReview(payload) {
  if (!window.PublicKeyCredential || !navigator.credentials) {
    throw new Error('Open the private HTTPS address in Safari to use a passkey.');
  }
  const review = await api(payload ? 'mobile/review' : 'mobile/passkey', payload || {});
  const {register, task, options, token} = review;
  const dialog = $('phoneReview');
  const submit = $('phoneConfirm'), cancel = $('phoneCancel');
  $('phoneTitle').textContent = register ? 'Set up a passkey' : task ? 'Confirm Auto Pay' : 'Test your passkey';
  $('phoneTerms').hidden = !task;
  $('phoneConsent').hidden = !task;
  $('phoneAgree').checked = false;
  if (task) {
    const details = [
      ['Zone',task.zone], ['Vehicle',task.vehicle], ['Start',format(task,stamp)],
      ['Duration',task.minutes+' min'], ['Keep Mac Awake',task.keepAwake?'Yes':'No'],
      ['Maximum with fees',dollars(task.maxCharge)+' USD'],
    ];
    $('phoneTerms').replaceChildren(...details.flatMap(([k,v])=>[element('dt',k), element('dd',v)]));
  }
  $('phoneText').textContent = register
    ? 'Create a passkey for this private dashboard. This step cannot schedule parking or charge you.'
    : task ? 'Authorize one real payment using the only saved Passport card at execution. The Mac will pay automatically without another prompt.'
    : 'Verify your passkey without scheduling parking or making a payment.';
  submit.textContent = register ? 'Create passkey' : task ? 'Authorize & Schedule' : 'Verify passkey';
  submit.disabled = Boolean(task);
  cancel.disabled = false;
  $('phoneAgree').onchange = () => { submit.disabled = !$('phoneAgree').checked; };
  const result = await new Promise((resolve,reject) => {
    dialog.oncancel = event => { event.preventDefault(); if (!cancel.disabled) resolve(null); };
    cancel.onclick = () => resolve(null);
    submit.onclick = async () => {
      if (submit.disabled || (task && !$('phoneAgree').checked)) return;
      cancel.disabled = submit.disabled = true;
      try {
        const publicKey = passkeyOptions(options);
        const key = register ? await navigator.credentials.create({publicKey})
                             : await navigator.credentials.get({publicKey});
        const credential = serializeKey(key);
        const action = register ? 'register' : task ? 'authorize' : 'test';
        resolve(await api('mobile/finish', {token,credential,action}));
      } catch (err) {
        reject(err instanceof DOMException ? new Error('Passkey verification did not finish. Nothing scheduled.') : err);
      }
    };
    dialog.showModal();
  }).finally(()=>dialog.close());
  if (!result) return null;
  if (register && payload) return phoneReview(payload);
  if (!task) {
    $('passkeyNote').textContent = register ? 'Passkey created. No task scheduled.' : 'Passkey verified. No task scheduled.';
    return null;
  }
  return result;
}

$('passkeyTest').onclick = async () => {
  $('passkeyTest').disabled = true;
  $('passkeyNote').textContent = '';
  try { await phoneReview(null); }
  catch (err) { $('passkeyNote').textContent = err.message; }
  finally { $('passkeyTest').disabled = false; }
};

form.onsubmit = async (e) => {
  e.preventDefault();
  if ($('save').disabled) return;
  submitting = true;
  updateStatus();
  $('error').hidden = true;
  try {
    const maxCharge = $('maxCharge').value.trim();
    const payload = {
      keepAwake: String($('keepAwake').checked),
      mode: autoPay ? 'auto_pay' : 'dry_run',
      maxCharge,
      repeat: $('repeat').value,
      days: chosenDays(),
      zone: $('zone').value,
      vehicle: $('vehicle').value,
      minutes: $('minutes').value,
      when: $('date').value + ' ' + $('time').value,
      fold: $('fold').value,
    };
    const created = autoPay && serverState?.remote ? await phoneReview(payload) : await api('tasks', payload);
    if (!created) return;
    filter = 'upcoming';
    resetAwake();
    toast(
      created.autoPay
        ? 'One-time Auto Pay scheduled.'
        : created.repeatDays
          ? 'Series scheduled. First run: ' + format(created, stamp)
          : 'Dry run scheduled.',
    );
    await load();
    render();
    $('tasks').scrollTop = 0;
    if (serverState?.remote) $('taskPanel').scrollIntoView();
  } catch (e) {
    if (serverState?.remote && e instanceof TypeError) {
      $('error').textContent = 'Connection lost. Check Tasks on the Mac before scheduling again.';
      $('error').hidden = false;
      return;
    }
    if (e.message.includes('maximum charge')) {
      form.querySelector('.safety').open = true;
      $('maxCharge').focus();
    }
    const repeated = e.message.includes('--fold first');
    $('error').textContent = repeated
      ? 'This time occurs twice. Choose which hour to use.'
      : e.message;
    $('error').hidden = false;
    if (repeated) $('foldLabel').hidden = false;
  } finally {
    submitting = false;
    updateStatus();
  }
};
function chargeSummary() {
  const value = $('maxCharge').value.trim();
  const valid = /^\$?[0-9]+(?:\.[0-9]{1,2})?$/.test(value);
  form.querySelector('.safety summary').textContent = valid
    ? 'Payment Safety · $' + Number(value.replace('$', '')).toFixed(2) + ' max'
    : 'Payment Safety';
}
$('maxCharge').oninput = chargeSummary;
let power, powerVersion = 0, powerBusy = false;
const powerDialog = $('powerDialog');
function resetAwake() {
  $('keepAwake').checked = false;
  $('awakeNote').hidden = true;
}
$('keepAwake').onchange = () => { $('awakeNote').hidden = !$('keepAwake').checked; };

function powerHint() {
  const mode = $('powerMode').value;
  const next = tasks.find(t => t.status === 'pending');
  $('powerCustom').hidden = mode !== 'custom';
  $('powerHours').disabled = $('powerMinutes').disabled = mode !== 'custom';
  $('powerHint').textContent = mode === 'next'
    ? next ? 'Until Zone ' + next.zone + ' finishes or is canceled · ' + format(next, stamp)
      : 'No upcoming tasks. Schedule one first or choose another duration.'
    : mode === 'custom' ? 'Starts now and stops when the timer ends.'
    : 'Stays on until you stop it or quit the local server.';
  $('powerStart').disabled = powerBusy || !power || (mode === 'next' && !next);
  $('powerStop').disabled = powerBusy || !power;
}

function displayPower(data) {
  power = data;
  const pct = data?.battery.percent;
  const source = data?.battery.source;
  const low = source === 'Battery Power' && pct != null && pct <= 20;
  $('batteryText').textContent = [pct != null ? pct + '%' : '', source].filter(Boolean).join(' · ') || 'Battery unavailable';
  $('batteryFill').style.width = (pct ?? 0) + '%';
  document.querySelector('.battery').classList.toggle('low', low);
  $('powerOpen').disabled = !data;
  $('powerState').textContent = !data ? 'Unknown' : data.active ? 'On' : 'Off';
  $('powerState').classList.toggle('on', Boolean(data?.active));
  const reasons = [];
  if (data?.mode === 'custom') {
    const minutes = Math.ceil(data.seconds / 60);
    const hours = Math.floor(minutes / 60);
    reasons.push(minutes > 0 ? (hours ? hours + 'h ' : '') + minutes % 60 + 'm left' : 'Ending…');
  }
  if (data?.mode === 'manual') reasons.push('Until manually stopped');
  if (data?.mode === 'next') {
    const target = tasks.find(t => t.id === data.target);
    reasons.push(target ? 'Until Zone ' + target.zone + ' finishes' : 'Until next task finishes');
  }
  if (data?.automatic) reasons.push('Automatic for ' + data.automatic + (data.automatic === 1 ? ' task' : ' tasks'));
  $('powerSummary').textContent = reasons.join(' · ');
  $('powerDetails').textContent = !data ? 'Power settings unavailable.' :
    (data.active ? 'On · ' + reasons.join(' · ') : 'Off · Your Mac can sleep when idle.') +
    (data.automatic ? ' Task requests stay active independently until completion or cancellation.' : '');
  const warnings = [];
  if (low) warnings.push('Low battery. Connect power to prevent interruptions.');
  if (data?.error) warnings.push(data.error);
  if (!data && serverState) warnings.push('Power monitoring unavailable. Check your Mac before leaving it idle.');
  $('powerWarning').hidden = !warnings.length;
  $('powerWarning').textContent = warnings.join(' ');
  $('powerStop').hidden = !data?.mode;
  $('powerStart').textContent = data?.mode ? 'Update duration' : 'Start Keep Awake';
  powerHint();
}

async function refreshPower() {
  if (powerBusy) return;
  const request = ++powerVersion;
  const data = await api('power').catch(() => null);
  if (request === powerVersion) displayPower(data);
}
$('powerOpen').onclick = () => {
  $('powerMode').value = power.mode || (tasks.some(t => t.status === 'pending') ? 'next' : 'custom');
  if (power.mode === 'custom') {
    const minutes = Math.max(1, Math.ceil(power.seconds / 60));
    $('powerHours').value = Math.floor(minutes / 60);
    $('powerMinutes').value = minutes % 60;
  }
  $('powerError').hidden = true;
  powerHint();
  powerDialog.showModal();
};
$('powerMode').onchange = powerHint;
$('powerClose').onclick = () => powerDialog.close();
async function changePower(mode) {
  if (powerBusy) return;
  ++powerVersion;
  powerBusy = true;
  powerHint();
  try {
    const minutes = Number($('powerHours').value) * 60 + Number($('powerMinutes').value);
    const target = tasks.find(t => t.status === 'pending')?.id || '';
    const data = await api('power', {mode, target, minutes: String(minutes)});
    displayPower(data);
    powerDialog.close();
    toast(mode === 'off' ? (data.active ? 'Manual mode stopped. Task protection remains on.' : 'Keep Mac Awake stopped.')
      : 'Keep Mac Awake updated.');
  } catch (error) {
    $('powerError').textContent = error.message;
    $('powerError').hidden = false;
  } finally {
    powerBusy = false;
    powerHint();
  }
}
$('powerForm').onsubmit = (event) => {
  event.preventDefault();
  if (!$('powerStart').disabled) changePower($('powerMode').value);
};
$('powerStop').onclick = () => changePower('off');
setInterval(() => {
  if (!document.hidden && power?.active) refreshPower();
}, 3000);

$('refresh').onclick = () => load(true);
load();
setInterval(() => {
  if (!document.hidden) load();
}, 15000);
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) load();
});
