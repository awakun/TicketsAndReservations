// ==UserScript==
// @name         Crystal Mountain Parking Helper
// @namespace    https://parking.crystalmountainresort.com/
// @version      0.3.0
// @description  Watches for a parking spot on your dates, adds it to your cart, selects your vehicle and checks out $0.00 spots.
// @match        https://parking.crystalmountainresort.com/*
// @run-at       document-idle
// @grant        none
// ==/UserScript==

/*
 * How it works (everything runs in your own, logged-in browser tab):
 *   1. On the calendar page (/), while armed, it polls the same /events/ feed the
 *      calendar uses, every POLL_SECONDS.
 *   2. When a target date shows a car spot available, it reloads the calendar, clicks
 *      that day and clicks the spot, exactly as you would. The site's own CAPTCHA
 *      (ALTCHA) is solved by your browser as normal.
 *   3. On /cart/ it selects your vehicle. If the cart totals $0.00 and "Check out
 *      $0.00 spots for me" is on, it checks out the way the Checkout button does,
 *      but identifies itself as automated (X-CM-Automation: 1). If the site refuses,
 *      or the cart isn't free, it highlights Checkout and alerts you to click it.
 */
(function () {
  'use strict';

  const POLL_SECONDS = 30;          // don't go lower; be kind to the site
  const STORE_KEY = 'cmParkingHelper';
  const BASE = 'https://parking.crystalmountainresort.com';

  const $ = window.jQuery;
  if (!$) return;

  // --- State (survives reloads and the jump to /cart/) -----------------------
  function load() {
    try { return JSON.parse(localStorage.getItem(STORE_KEY)) || {}; } catch (e) { return {}; }
  }
  function save(patch) {
    const next = Object.assign(load(), patch);
    localStorage.setItem(STORE_KEY, JSON.stringify(next));
    return next;
  }
  function targetDates(state) {
    return (state.dates || '').split(',').map(d => d.trim()).filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d)).sort();
  }

  // --- Alerts ------------------------------------------------------------------
  function beep(times) {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      for (let i = 0; i < times; i++) {
        const osc = ctx.createOscillator();
        osc.frequency.value = 880;
        osc.connect(ctx.destination);
        osc.start(ctx.currentTime + i * 0.4);
        osc.stop(ctx.currentTime + i * 0.4 + 0.2);
      }
    } catch (e) { /* no audio, fine */ }
  }
  function notify(title, body) {
    beep(3);
    document.title = '!!! ' + title;
    if (window.Notification && Notification.permission === 'granted') {
      new Notification(title, { body: body, requireInteraction: true });
    }
  }

  // --- Panel -------------------------------------------------------------------
  let statusEl;
  function setStatus(text) {
    if (statusEl) statusEl.textContent = text;
    console.log('[parking helper]', text);
  }
  function buildPanel() {
    const state = load();
    const panel = $(
      '<div style="position:fixed;bottom:12px;right:12px;z-index:99999;background:#fff;border:2px solid #0d6efd;' +
      'border-radius:8px;padding:10px;font:13px sans-serif;width:260px;box-shadow:0 2px 8px rgba(0,0,0,.3)">' +
      '<b>Parking helper</b><br>' +
      '<div style="display:flex;gap:4px;margin-top:4px"><input type="date" id="cmphPick" style="flex:1">' +
      '<button id="cmphAdd" class="btn btn-sm btn-outline-primary">Add</button></div>' +
      '<label style="margin-top:4px;width:100%">Dates to watch<input id="cmphDates" style="width:100%" ' +
      'placeholder="2026-12-19,2026-12-20"></label>' +
      '<label style="margin-top:4px;width:100%">Vehicle<select id="cmphVehicle" style="width:100%">' +
      '<option value="">Loading your vehicles...</option></select></label>' +
      '<label style="display:block;margin-top:4px"><input type="checkbox" id="cmphAuto"> Check out $0.00 spots for me</label>' +
      '<button id="cmphArm" class="btn btn-sm mt-1 w-100"></button>' +
      '<div id="cmphStatus" style="margin-top:6px;color:#333"></div></div>');
    $('body').append(panel);
    statusEl = panel.find('#cmphStatus')[0];
    panel.find('#cmphDates').val(state.dates || '');
    panel.find('#cmphPick').attr('min', new Date().toLocaleDateString('en-CA'));
    panel.find('#cmphAdd').on('click', function () {
      const picked = panel.find('#cmphPick').val();
      if (!picked) return;
      const dates = targetDates({ dates: panel.find('#cmphDates').val() + ',' + picked });
      panel.find('#cmphDates').val(Array.from(new Set(dates)).join(','));
      save({ dates: panel.find('#cmphDates').val() });
    });
    loadVehicles(panel.find('#cmphVehicle'));
    panel.find('#cmphAuto').prop('checked', state.autoCheckout !== false)
      .on('change', function () { save({ autoCheckout: this.checked }); });
    const armBtn = panel.find('#cmphArm');
    const paint = s => armBtn.text(s.armed ? 'Disarm' : 'Arm')
      .toggleClass('btn-danger', !!s.armed).toggleClass('btn-success', !s.armed);
    paint(state);
    armBtn.on('click', function () {
      const s = load();
      const dates = panel.find('#cmphDates').val().trim();
      if (!s.armed && !targetDates({ dates: dates }).length) {
        setStatus('Enter at least one date first.');
        return;
      }
      if (!s.armed && window.Notification && Notification.permission === 'default') {
        Notification.requestPermission();
      }
      const next = save({ armed: !s.armed, dates: dates, grab: null });
      paint(next);
      if (next.armed && location.pathname !== '/') {
        location.href = BASE + '/';
        return;
      }
      setStatus(next.armed ? 'Armed.' : 'Disarmed.');
      if (next.armed) poll();
    });
  }

  // Fill the panel's vehicle list from the logged-in account (the site's own vehicles API).
  async function loadVehicles(select) {
    select.on('change', function () {
      save({ vehicleId: this.value, vehicleName: $(this).find('option:selected').text() });
    });
    let vehicles = [];
    try {
      const data = await $.getJSON(BASE + '/api/?vehicles=1');
      if (data.status !== 'ok') throw new Error('not logged in');
      vehicles = data.data || [];
    } catch (e) {
      select.html('<option value="">Log in to load your vehicles</option>');
      return;
    }
    if (!vehicles.length) {
      select.html('<option value="">No vehicles on this account</option>');
      return;
    }
    select.empty();
    vehicles.forEach(v => select.append($('<option>').val(String(v.id))
      .text([v.plate, v.year, v.make, v.model].filter(Boolean).join(' '))));
    const saved = load().vehicleId;
    const pick = vehicles.some(v => String(v.id) === saved) ? saved : String(vehicles[0].id);
    select.val(pick).trigger('change');
  }

  // --- Helpers -----------------------------------------------------------------
  function waitFor(test, timeoutMs) {
    return new Promise(resolve => {
      const start = Date.now();
      (function check() {
        const found = test();
        if (found || Date.now() - start > timeoutMs) return resolve(found || null);
        setTimeout(check, 250);
      })();
    });
  }
  function addDay(iso) {
    const d = new Date(iso + 'T12:00:00Z');
    d.setUTCDate(d.getUTCDate() + 1);
    return d.toISOString().slice(0, 10);
  }

  // --- Calendar page: poll, then grab ------------------------------------------
  let pollTimer = null;
  async function poll() {
    clearTimeout(pollTimer);
    const state = load();
    if (!state.armed) return;
    const dates = targetDates(state);
    const url = BASE + '/events/?rettype=collective&start=' + dates[0] + '&end=' + addDay(dates[dates.length - 1]);
    try {
      const resp = await fetch(url, {
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'XMLHttpRequest', Accept: 'application/json, text/javascript, */*; q=0.01' },
      });
      const events = await resp.json();
      const open = (Array.isArray(events) ? events : []).find(e =>
        dates.includes((e.start || '').slice(0, 10)) && e.className === 'fc-available');
      if (open) {
        const date = open.start.slice(0, 10);
        save({ grab: date });
        notify('Parking found for ' + date, 'Adding it to your cart...');
        location.reload();  // the calendar only loads availability on page load
        return;
      }
      setStatus('Watching ' + dates.join(', ') + ': none open. Last check ' + new Date().toLocaleTimeString() + '.');
    } catch (e) {
      setStatus('Check failed (' + e.message + '). Retrying.');
    }
    pollTimer = setTimeout(poll, POLL_SECONDS * 1000);
  }

  function findDay(date) {
    let match = null;
    $('#calendar .calendar_day[data-json]').each(function () {
      try {
        if ((JSON.parse(this.dataset.json).start || '').slice(0, 10) === date) match = this;
      } catch (e) { /* skip */ }
    });
    return match;
  }

  async function grab(date) {
    setStatus('Opening ' + date + '...');
    let day = await waitFor(() => findDay(date), 10000);
    if (!day && $('#calendarNavRight').length) {  // date is in next month's view
      $('#calendarNavRight').trigger('click');
      day = await waitFor(() => findDay(date), 10000);
    }
    if (!day) {
      setStatus(date + ' not found on the calendar. Back to watching.');
      return false;
    }
    $(day).trigger('click');
    const spot = await waitFor(() => $('#spot-select .add2cart[data-type="car"]')[0], 5000);
    if (!spot) {
      setStatus(date + ' is no longer available. Back to watching.');
      return false;
    }
    // Give the browser's ALTCHA a moment to finish; the site retries once on its own if not.
    await waitFor(() => { const i = document.querySelector('#cmAltcha input[name="altcha"]'); return i && i.value; }, 8000);
    setStatus('Adding ' + date + ' to your cart...');
    $(spot).trigger('click');  // the site's handler adds to cart and goes to /cart/
    return true;
  }

  async function runCalendar() {
    const state = load();
    if (!state.armed) {
      setStatus('Disarmed. Enter dates and click Arm.');
      return;
    }
    if (state.grab) {
      const date = state.grab;
      save({ grab: null, pending: date });
      if (await grab(date)) return;
      save({ pending: null });
    }
    poll();
  }

  // --- Cart page: select the vehicle, point at Checkout --------------------------
  async function runCart() {
    const state = load();
    if (!state.pending) {
      setStatus(state.armed ? 'Armed. Go to the calendar page to watch.' : 'Disarmed.');
      return;
    }
    const date = state.pending;
    const error = new URLSearchParams(location.search).get('error');
    if (error || !$('.remove-pass').length) {
      save({ pending: null });
      setStatus('Could not add ' + date + ' (' + (error || 'cart is empty') + '). Back to watching in 5s.');
      setTimeout(() => { location.href = BASE + '/'; }, 5000);
      return;
    }
    // The site drops the vehicle picker and Checkout button when the item has gone out of stock.
    if (/out of stock/i.test($('#passes').text())) {
      save({ pending: null });
      setStatus(date + ' went out of stock before checkout. Back to watching in 5s.');
      setTimeout(() => { location.href = BASE + '/'; }, 5000);
      return;
    }
    save({ pending: null, armed: false });  // got one; stop watching

    const vehicleId = state.vehicleId;
    const plate = await waitFor(() => $('#plate')[0], 5000);
    if (plate && vehicleId && $(plate).find('option').filter(function () { return this.value === vehicleId; }).length) {
      $(plate).val(vehicleId).trigger('change');
    }
    const vehicleNote = vehicleId ? 'Vehicle: ' + (state.vehicleName || vehicleId) + '.'
      : 'Pick a vehicle in the helper panel.';

    if (vehicleId && state.autoCheckout !== false) {
      setStatus(date + ' is in your cart. ' + vehicleNote + ' Checking out...');
      const result = await checkoutFree(vehicleId);
      if (result.ok) {
        notify('Parking reserved for ' + date, 'Checkout complete.');
        location.href = result.confirmation;
        return;
      }
      handOff(date, 'Auto-checkout didn\'t go through: ' + result.reason + '. ' + vehicleNote);
      return;
    }
    handOff(date, vehicleNote);
  }

  function handOff(date, note) {
    $('#btnCheckout').css({ outline: '4px solid #ff0', 'box-shadow': '0 0 16px #f00' })[0]
      ?.scrollIntoView({ block: 'center' });
    setStatus(date + ' is in your cart. ' + note + ' Click Checkout (holds last ~10 min).');
    notify('Parking for ' + date + ' is in your cart', note + ' Click Checkout now.');
  }

  // Same calls as the cart page's Checkout button, for $0.00 carts only. It says it's
  // automated (X-CM-Automation: 1), so the site can refuse; you then click Checkout.
  // Paid carts are never checked out here: they go through Square's card form.
  async function checkoutFree(plateId) {
    let total = 0;
    $('.remove-pass').each(function () { total += parseFloat(this.dataset.amt); });
    if (!(total === 0)) return { ok: false, reason: 'cart total isn\'t $0.00' };
    let addnlData = '';
    let missing = false;
    $('.addnlinfo').each(function () {
      if (!this.value) missing = true;
      addnlData += '&cart[' + this.dataset.id + '][' + this.dataset.fld + ']=' + encodeURIComponent(this.value);
    });
    if (missing) return { ok: false, reason: 'the cart needs extra details' };
    try {
      const start = await $.getJSON(BASE + '/cart/?start_tran=1');
      if (start.status === 'failed') return { ok: false, reason: start.msg || 'checkout start refused' };
      const data = await $.ajax({
        url: BASE + '/api/?checkout=zero-total&plate=' + encodeURIComponent(plateId) + addnlData,
        dataType: 'json',
        headers: { 'X-CM-Checkout': start.freeTicket || '', 'X-CM-Automation': '1' },
      });
      if (data.status === 'ok') {
        return { ok: true, confirmation: BASE + '/purchases/?complete=' + start.willcomplete };
      }
      return { ok: false, reason: data.msg || data.status || 'refused' };
    } catch (xhr) {
      return { ok: false, reason: (xhr.responseJSON && xhr.responseJSON.msg) || 'request failed' };
    }
  }

  // --- Start -------------------------------------------------------------------
  buildPanel();
  if (location.pathname === '/') runCalendar();
  else if (location.pathname.startsWith('/cart')) runCart();
  else setStatus(load().armed ? 'Armed. Open the calendar page to watch.' : 'Disarmed.');
})();
