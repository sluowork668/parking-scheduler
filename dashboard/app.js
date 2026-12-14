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

function preview() {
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
  const successes = completed.filter((t) => t.executor === 'dry_run').length;
  const failures = tasks.filter((t) => t.executor === 'dry_run' && t.status === 'failed').length;
  const attempts = successes + failures;
  $('totalCount').textContent = tasks.length;
  $('completedCount').textContent = completed.length;
  $('upcomingCount').textContent = tasks.filter((t) => t.status === 'pending').length;
  $('successRate').textContent = attempts
    ? (successes / attempts).toLocaleString('en-US', { style: 'percent', maximumFractionDigits: 1 })
    : '—';
  $('successRate').title = attempts
    ? successes + ' of ' + attempts + ' finished dry runs succeeded'
    : 'No finished dry runs yet';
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
      element('span', format(task, clock) + ' · ' + task.minutes + ' min · ' + task.vehicle),
    );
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

async function load(manual = false) {
  const current = ++version;
  try {
    const data = await api('tasks');
    if (current !== version) return;
    $('connection').textContent = 'Local dashboard';
    document.querySelector('.local').classList.remove('offline');
    $('date').min = data.today;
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
    if (manual) toast('Tasks refreshed.');
  } catch {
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
  if (task.status === 'canceled') return 'Canceled before execution. No price check was performed.';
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
  $('logMode').textContent =
    task.executor === 'dry_run'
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
  if (task.repeatDays) fields.push(['Repeat', rule(task.repeatDays)]);
  if (task.started) fields.push(['Started', format(task, stamp, task.started)]);
  fields.push([
    'Maximum charge',
    task.maxCharge == null ? 'Not set' : '$' + (task.maxCharge / 100).toFixed(2),
  ]);
  $('safetyText').textContent = safetyText(task);
  detail
    .querySelector('dl')
    .replaceChildren(...fields.flatMap(([k, v]) => [element('dt', k), element('dd', v)]));
  $('note').textContent =
    task.note ||
    {
      pending:
        'The local scheduler runs a simulation. It will not start parking or make a payment.',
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
form.onsubmit = async (e) => {
  e.preventDefault();
  if ($('save').disabled) return;
  $('save').disabled = true;
  $('error').hidden = true;
  try {
    const maxCharge = $('maxCharge').value.trim();
    const created = await api('tasks', {
      maxCharge,
      repeat: $('repeat').value,
      days: chosenDays(),
      zone: $('zone').value,
      vehicle: $('vehicle').value,
      minutes: $('minutes').value,
      when: $('date').value + ' ' + $('time').value,
      fold: $('fold').value,
    });
    filter = 'upcoming';
    toast(
      created.repeatDays
        ? 'Series scheduled. First run: ' + format(created, stamp)
        : 'Dry run scheduled.',
    );
    await load();
    render();
    $('tasks').scrollTop = 0;
  } catch (e) {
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
    $('save').disabled = false;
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
$('refresh').onclick = () => load(true);
load();
setInterval(() => {
  if (!document.hidden) load();
}, 15000);
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) load();
});
