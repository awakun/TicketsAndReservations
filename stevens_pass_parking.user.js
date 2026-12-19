// ==UserScript==
// @name         Stevens Pass Parking Helper
// @namespace    https://reserve.inflowparking.com/
// @version      0.1.0
// @description  Watches Stevens Pass (Inflow) parking availability on your dates, holds a matching spot, attaches your vehicle, and checks out $0.00 spots.
// @match        https://reserve.inflowparking.com/*
// @run-at       document-idle
// @grant        none
// ==/UserScript==

/*
 * How it works (everything runs in your own, logged-in browser tab on reserve.inflowparking.com):
 *   1. Open https://reserve.inflowparking.com/qr/parkstevenspass/welcome and sign in.
 *   2. While armed, it polls Inflow's /calendar-availability endpoint every POLL_SECONDS
 *      using your browser's Cognito session (refreshing your ID token automatically when
 *      needed so overnight watching doesn't silently expire after 1 hour).
 *   3. When a watched date shows Available, it checks /calendar-rates and filters for the
 *      spot type you picked (e.g. Free general non-carpool, Free carpool, Any free, or Any
 *      including paid $20 spots).
 *   4. When a matching rate is available, it holds the spot (/select-rate), attaches your
 *      saved vehicle plate (/plate), and inspects /checkout:
 *      - If the spot is $0.00, requires no card/no-show authorization, and auto-checkout
 *        is on, it opens Inflow's /checkout route so the site completes the $0.00
 *        reservation and redirects to /confirmation.
 *      - Otherwise (paid spots, card/no-show required, or auto-checkout off), it leaves
 *        the spot held in your cart, alerts you, and opens /cart/ so you can finish
 *        payment manually in Stripe. Paid spots are never auto-charged.
 */
(function () {
  'use strict';

  const POLL_SECONDS = 30;                  // don't go lower; be kind to the site
  const QR_ID = 'parkstevenspass';
  const STORE_KEY = 'spParkingHelper';
  const WELCOME_KEY = 'welcomeToken';
  const RESERVE_API = 'https://reserve.prod.inflowservice.com';
  const GATED_API = 'https://gated.prod.inflowservice.com';
  const COGNITO_URL = 'https://cognito-idp.us-east-2.amazonaws.com/';
  const DEFAULT_CLIENT_ID = '2rgie6ca69hfcjh76hjrkjclei';

  // --- State (survives reloads and SPA navigations) ----------------------------
  function load() {
    try { return JSON.parse(localStorage.getItem(STORE_KEY)) || {}; } catch (e) { return {}; }
  }
  function save(patch) {
    const next = Object.assign(load(), patch);
    localStorage.setItem(STORE_KEY, JSON.stringify(next));
    return next;
  }
  function targetDates(state) {
    return (state.dates || '').split(',')
      .map(d => d.trim())
      .filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d))
      .sort();
  }

  function getStoredWelcome() {
    try { return JSON.parse(sessionStorage.getItem(WELCOME_KEY)) || null; } catch (e) { return null; }
  }
  function isStevensPassContext() {
    const s = load();
    const w = getStoredWelcome();
    return location.href.toLowerCase().includes(QR_ID) ||
      (w && w.qrLookupID === QR_ID) ||
      !!s.armed || !!s.checkingOut || !!s.held;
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

  // --- Cognito Auth (reads & refreshes Amplify's localStorage session) ---------
  function findCognitoSession() {
    const prefix = 'CognitoIdentityServiceProvider.';
    let clientId = null;
    let username = null;
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      const m = k && k.match(/^CognitoIdentityServiceProvider\.([^.]+)\.LastAuthUser$/);
      if (m) {
        clientId = m[1];
        username = localStorage.getItem(k);
        if (username) break;
      }
    }
    if (!username) {
      clientId = DEFAULT_CLIENT_ID;
      username = localStorage.getItem(prefix + clientId + '.LastAuthUser');
    }
    if (!username) return null;
    const base = prefix + clientId + '.' + username + '.';
    return {
      clientId: clientId,
      username: username,
      idTokenKey: base + 'idToken',
      accessTokenKey: base + 'accessToken',
      idToken: localStorage.getItem(base + 'idToken'),
      refreshToken: localStorage.getItem(base + 'refreshToken'),
    };
  }

  function jwtExp(token) {
    try {
      const part = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
      const payload = JSON.parse(atob(part));
      return typeof payload.exp === 'number' ? payload.exp : 0;
    } catch (e) {
      return 0;
    }
  }

  async function getCognitoIdToken(forceRefresh) {
    const sess = findCognitoSession();
    if (!sess) return null;
    const now = Math.floor(Date.now() / 1000);
    if (!forceRefresh && sess.idToken && jwtExp(sess.idToken) - now > 120) {
      return sess.idToken;
    }
    if (!sess.refreshToken) {
      return (sess.idToken && jwtExp(sess.idToken) > now) ? sess.idToken : null;
    }
    try {
      const resp = await fetch(COGNITO_URL, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-amz-json-1.1',
          'X-Amz-Target': 'AWSCognitoIdentityProviderService.InitiateAuth',
        },
        body: JSON.stringify({
          AuthFlow: 'REFRESH_TOKEN_AUTH',
          ClientId: sess.clientId,
          AuthParameters: { REFRESH_TOKEN: sess.refreshToken },
        }),
      });
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const data = await resp.json();
      const auth = data && data.AuthenticationResult;
      if (auth && auth.IdToken) {
        localStorage.setItem(sess.idTokenKey, auth.IdToken);
        if (auth.AccessToken) localStorage.setItem(sess.accessTokenKey, auth.AccessToken);
        return auth.IdToken;
      }
    } catch (e) {
      console.warn('[stevens parking helper] Cognito refresh failed:', e);
    }
    return (sess.idToken && jwtExp(sess.idToken) > now) ? sess.idToken : null;
  }

  // --- Inflow API helpers ------------------------------------------------------
  async function apiPost(baseUrl, path, body, bearerToken) {
    const headers = {
      Accept: 'application/json',
      'Content-Type': 'application/json',
    };
    if (bearerToken) headers.Authorization = 'Bearer ' + bearerToken;
    const resp = await fetch(baseUrl + path, {
      method: 'POST',
      headers: headers,
      cache: 'no-cache',
      body: JSON.stringify(body || {}),
    });
    const text = await resp.text();
    let parsed = null;
    try { parsed = JSON.parse(text); } catch (e) { /* non-JSON */ }
    if (!resp.ok) {
      if (parsed && typeof parsed === 'object' && 'failReason' in parsed) return parsed;
      throw new Error('HTTP ' + resp.status + (text ? ': ' + text.slice(0, 120) : ''));
    }
    return parsed;
  }

  async function ensureWelcomeSession(forceNew) {
    if (!forceNew) {
      const existing = getStoredWelcome();
      if (existing && existing.qrLookupID === QR_ID && existing.token && existing.epochTime) {
        return existing;
      }
    }
    const res = await apiPost(RESERVE_API, '/welcome', { qr: QR_ID }, null);
    if (!res || res.failReason || !res.sessionToken) {
      throw new Error('welcome failed: ' + ((res && res.failReason) || 'no token'));
    }
    const next = {
      qrLookupID: QR_ID,
      token: res.sessionToken,
      epochTime: String(Date.now()),
    };
    sessionStorage.setItem(WELCOME_KEY, JSON.stringify(next));
    return next;
  }

  async function reservePost(path, body, allowRetry) {
    let welcome = await ensureWelcomeSession(false);
    const payload = body ? Object.assign({}, body) : {};
    let res = await apiPost(RESERVE_API, path, payload, welcome.token);
    if (allowRetry !== false && res &&
        (res.failReason === 'Unauthorized' || res.failReason === 'CognitoTokenExpired')) {
      if (res.failReason === 'Unauthorized') {
        welcome = await ensureWelcomeSession(true);
      }
      if ('cognitoIDToken' in payload) {
        const fresh = await getCognitoIdToken(true);
        if (fresh) payload.cognitoIDToken = fresh;
      }
      res = await apiPost(RESERVE_API, path, payload, welcome.token);
    }
    return { data: res, welcome: welcome };
  }

  // --- Rate filtering ----------------------------------------------------------
  function formatPrice(val) {
    const num = Number(val);
    if (!Number.isFinite(num) || num === 0) return 'FREE';
    return '$' + num.toFixed(2);
  }

  function rateMatches(rate, state) {
    if (!rate || rate.rateStatus !== 'Available') return false;
    const price = Number(rate.finalPrice || 0);
    const name = String(rate.rateName || '');
    const isCarpool = /carpool/i.test(name);
    const pref = state.spotType || 'free-general';
    if (pref === 'free-general' && (price !== 0 || isCarpool)) return false;
    if (pref === 'free-carpool' && (price !== 0 || !isCarpool)) return false;
    if (pref === 'any-free' && price !== 0) return false;
    const filter = (state.nameFilter || '').trim().toLowerCase();
    if (filter && !name.toLowerCase().includes(filter)) return false;
    return true;
  }

  // --- Panel UI ----------------------------------------------------------------
  let panelEl = null;
  let statusEl = null;
  let calendarRowEl = null;
  let calendarSelectEl = null;
  let vehicleSelectEl = null;
  let armBtnEl = null;

  function setStatus(text) {
    if (statusEl) statusEl.textContent = text;
    console.log('[stevens parking helper]', text);
  }

  function paintArmButton(armed) {
    if (!armBtnEl) return;
    armBtnEl.textContent = armed ? 'Disarm' : 'Arm';
    armBtnEl.style.background = armed ? '#dc3545' : '#198754';
  }

  function buildPanel() {
    if (panelEl) return;
    const state = load();
    panelEl = document.createElement('div');
    panelEl.id = 'spphPanel';
    panelEl.style.cssText =
      'position:fixed;bottom:12px;right:12px;z-index:99999;background:#fff;color:#111;' +
      'border:2px solid #0264A3;border-radius:10px;padding:10px;font:13px/1.35 system-ui,sans-serif;' +
      'width:290px;box-shadow:0 4px 14px rgba(0,0,0,.28)';

    const todayIso = new Date().toLocaleDateString('en-CA');
    panelEl.innerHTML =
      '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px">' +
      '  <b style="color:#00254D">Stevens Pass Parking Helper</b>' +
      '  <button id="spphToggle" type="button" title="Minimize/Expand" ' +
      '    style="border:1px solid #ccc;background:#f5f5f5;color:#111;border-radius:4px;padding:0 6px;cursor:pointer;font-size:13px">–</button>' +
      '</div>' +
      '<div id="spphBody">' +
      '  <div style="display:flex;gap:4px;margin-top:6px">' +
      '    <input type="date" id="spphPick" min="' + todayIso + '" style="flex:1;padding:3px;border:1px solid #bbb;border-radius:4px;color:#111;background:#fff">' +
      '    <button id="spphAdd" type="button" style="border:1px solid #0264A3;background:#EDF6FF;color:#00254D;border-radius:4px;padding:3px 8px;cursor:pointer;font-weight:600">Add</button>' +
      '  </div>' +
      '  <label style="display:block;margin-top:6px">Dates to watch' +
      '    <input id="spphDates" placeholder="2026-12-19,2026-12-20" style="width:100%;box-sizing:border-box;margin-top:2px;padding:4px;border:1px solid #bbb;border-radius:4px;color:#111;background:#fff">' +
      '  </label>' +
      '  <label id="spphCalRow" style="display:none;margin-top:6px">Calendar' +
      '    <select id="spphCalendar" style="width:100%;box-sizing:border-box;margin-top:2px;padding:4px;border:1px solid #bbb;border-radius:4px;color:#111;background:#fff"></select>' +
      '  </label>' +
      '  <label style="display:block;margin-top:6px">Vehicle' +
      '    <div style="display:flex;gap:4px;margin-top:2px">' +
      '      <select id="spphVehicle" style="flex:1;min-width:0;padding:4px;border:1px solid #bbb;border-radius:4px;color:#111;background:#fff">' +
      '        <option value="">Loading vehicles...</option>' +
      '      </select>' +
      '      <button id="spphReload" type="button" title="Reload account vehicles & calendars" ' +
      '        style="border:1px solid #bbb;background:#f5f5f5;color:#111;border-radius:4px;padding:3px 7px;cursor:pointer">↻</button>' +
      '    </div>' +
      '  </label>' +
      '  <label style="display:block;margin-top:6px">Spot type' +
      '    <select id="spphSpotType" style="width:100%;box-sizing:border-box;margin-top:2px;padding:4px;border:1px solid #bbb;border-radius:4px;color:#111;background:#fff">' +
      '      <option value="free-general">Free general only ($0, non-carpool)</option>' +
      '      <option value="free-carpool">Free carpool ($0, carpool)</option>' +
      '      <option value="any-free">Any free ($0.00)</option>' +
      '      <option value="any">Any available (incl. paid)</option>' +
      '    </select>' +
      '  </label>' +
      '  <label style="display:block;margin-top:6px">Rate name filter (optional)' +
      '    <input id="spphNameFilter" placeholder="e.g. General, Carpool, Lot A" style="width:100%;box-sizing:border-box;margin-top:2px;padding:4px;border:1px solid #bbb;border-radius:4px;color:#111;background:#fff">' +
      '  </label>' +
      '  <label style="display:flex;align-items:center;gap:6px;margin-top:6px;cursor:pointer">' +
      '    <input type="checkbox" id="spphAuto"> Check out $0.00 spots for me' +
      '  </label>' +
      '  <button id="spphArm" type="button" style="margin-top:8px;width:100%;padding:6px;border:none;border-radius:5px;color:#fff;font-weight:600;cursor:pointer"></button>' +
      '  <div id="spphStatus" style="margin-top:6px;font-size:12px;color:#333;word-break:break-word"></div>' +
      '</div>';

    document.body.appendChild(panelEl);

    const bodyEl = panelEl.querySelector('#spphBody');
    const toggleBtn = panelEl.querySelector('#spphToggle');
    const pickEl = panelEl.querySelector('#spphPick');
    const addBtn = panelEl.querySelector('#spphAdd');
    const datesEl = panelEl.querySelector('#spphDates');
    calendarRowEl = panelEl.querySelector('#spphCalRow');
    calendarSelectEl = panelEl.querySelector('#spphCalendar');
    vehicleSelectEl = panelEl.querySelector('#spphVehicle');
    const reloadBtn = panelEl.querySelector('#spphReload');
    const spotTypeEl = panelEl.querySelector('#spphSpotType');
    const nameFilterEl = panelEl.querySelector('#spphNameFilter');
    const autoEl = panelEl.querySelector('#spphAuto');
    armBtnEl = panelEl.querySelector('#spphArm');
    statusEl = panelEl.querySelector('#spphStatus');

    if (state.minimized) {
      bodyEl.style.display = 'none';
      toggleBtn.textContent = '+';
    }
    toggleBtn.addEventListener('click', () => {
      const hidden = bodyEl.style.display === 'none';
      bodyEl.style.display = hidden ? '' : 'none';
      toggleBtn.textContent = hidden ? '–' : '+';
      save({ minimized: !hidden });
    });

    datesEl.value = state.dates || '';
    datesEl.addEventListener('change', () => save({ dates: datesEl.value.trim() }));
    addBtn.addEventListener('click', () => {
      if (!pickEl.value) return;
      const merged = Array.from(new Set(targetDates({ dates: datesEl.value + ',' + pickEl.value })));
      datesEl.value = merged.join(',');
      save({ dates: datesEl.value });
    });

    calendarSelectEl.addEventListener('change', () => {
      save({ calendarId: calendarSelectEl.value });
    });

    vehicleSelectEl.addEventListener('change', () => {
      const opt = vehicleSelectEl.options[vehicleSelectEl.selectedIndex];
      save({ plate: vehicleSelectEl.value, plateLabel: opt ? opt.textContent : '' });
    });

    reloadBtn.addEventListener('click', () => loadAccountData(true));

    spotTypeEl.value = state.spotType || 'free-general';
    spotTypeEl.addEventListener('change', () => save({ spotType: spotTypeEl.value }));

    nameFilterEl.value = state.nameFilter || '';
    nameFilterEl.addEventListener('input', () => save({ nameFilter: nameFilterEl.value }));

    autoEl.checked = state.autoCheckout !== false;
    autoEl.addEventListener('change', () => save({ autoCheckout: autoEl.checked }));

    paintArmButton(!!state.armed);
    armBtnEl.addEventListener('click', async () => {
      const cur = load();
      const rawDates = datesEl.value.trim();
      if (!cur.armed && !targetDates({ dates: rawDates }).length) {
        setStatus('Add at least one date first.');
        return;
      }
      if (!cur.armed) {
        const tok = await getCognitoIdToken(false);
        if (!tok) {
          setStatus('Sign in to your Park Stevens Pass account first.');
          return;
        }
        if (window.Notification && Notification.permission === 'default') {
          Notification.requestPermission();
        }
      }
      const next = save({
        armed: !cur.armed,
        dates: rawDates,
        spotType: spotTypeEl.value,
        nameFilter: nameFilterEl.value,
        checkingOut: null,
        held: null,
      });
      paintArmButton(!!next.armed);
      clearTimeout(pollTimer);
      if (next.armed) {
        setStatus('Armed. Checking availability...');
        poll();
      } else {
        setStatus('Disarmed.');
      }
    });
  }

  // --- Load saved plates & booking calendars from logged-in account ------------
  let accountLoaded = false;

  async function loadAccountData(verbose) {
    const idToken = await getCognitoIdToken(false);
    if (!idToken) {
      accountLoaded = false;
      if (vehicleSelectEl) {
        vehicleSelectEl.innerHTML = '<option value="">Sign in to load your vehicles</option>';
      }
      if (verbose) setStatus('Not signed in. Sign in at Park Stevens Pass first.');
      return false;
    }

    // 1. Load saved plates from /account
    try {
      const welcome = getStoredWelcome();
      const acct = await apiPost(GATED_API, '/account', { cognitoIDToken: idToken }, welcome && welcome.token);
      const plates = (acct && acct.savedPlates) || [];
      if (vehicleSelectEl) {
        vehicleSelectEl.innerHTML = '';
        plates.forEach(p => {
          const opt = document.createElement('option');
          opt.value = p.plate;
          opt.textContent = p.nickname ? (p.nickname + ' (' + p.plate + ')') : p.plate;
          vehicleSelectEl.appendChild(opt);
        });
        const skipOpt = document.createElement('option');
        skipOpt.value = '';
        skipOpt.textContent = plates.length ? '(Add license plate later)' : 'No saved plates (add later)';
        vehicleSelectEl.appendChild(skipOpt);

        const saved = load().plate;
        const pick = (saved && plates.some(p => p.plate === saved))
          ? saved
          : (plates.length ? plates[0].plate : '');
        vehicleSelectEl.value = pick;
        const sel = vehicleSelectEl.options[vehicleSelectEl.selectedIndex];
        save({ plate: pick, plateLabel: sel ? sel.textContent : '' });
      }
    } catch (e) {
      console.warn('[stevens parking helper] Could not load vehicles:', e);
      if (vehicleSelectEl) {
        vehicleSelectEl.innerHTML = '<option value="">Could not load vehicles (click ↻)</option>';
      }
    }

    // 2. Load booking calendars from /calendars
    try {
      const { data: calResp } = await reservePost('/calendars', { cognitoIDToken: idToken });
      const cals = (calResp && calResp.calendars) || [];
      if (cals.length && calendarSelectEl) {
        calendarSelectEl.innerHTML = '';
        cals.forEach(c => {
          const opt = document.createElement('option');
          opt.value = c.bookingCalendarID;
          opt.textContent = c.bookingCalendarName || c.name || c.bookingCalendarID;
          calendarSelectEl.appendChild(opt);
        });
        const savedCal = load().calendarId;
        const pickCal = (savedCal && cals.some(c => c.bookingCalendarID === savedCal))
          ? savedCal
          : cals[0].bookingCalendarID;
        calendarSelectEl.value = pickCal;
        save({ calendarId: pickCal });
        if (calendarRowEl) calendarRowEl.style.display = cals.length > 1 ? 'block' : 'none';
      }
    } catch (e) {
      console.warn('[stevens parking helper] Could not load calendars:', e);
    }

    accountLoaded = true;
    if (verbose) setStatus('Account vehicles & calendars refreshed.');
    return true;
  }

  // --- Polling & booking -------------------------------------------------------
  let pollTimer = null;
  let pollingNow = false;

  async function ensureFreshSessionForBooking(calendarId, date, idToken) {
    let welcome = await ensureWelcomeSession(false);
    try {
      const status = await apiPost(RESERVE_API, '/session-status', {}, welcome.token);
      if (!status || status.failReason || status.status === 'Complete') {
        welcome = await ensureWelcomeSession(true);
      }
    } catch (e) {
      welcome = await ensureWelcomeSession(true);
    }
    // Bind the calendar & date in the session before select-rate
    const month = date.slice(0, 7);
    await apiPost(RESERVE_API, '/calendar-availability', {
      bookingCalendarID: calendarId,
      cognitoIDToken: idToken,
      month: month,
    }, welcome.token);
    const ratesResp = await apiPost(RESERVE_API, '/calendar-rates', {
      cognitoIDToken: idToken,
      dateOnly: date,
    }, welcome.token);
    return { welcome: welcome, ratesResp: ratesResp };
  }

  async function grabRate(calendarId, date, targetRate, idToken) {
    const state = load();
    setStatus('Holding ' + date + ' (' + targetRate.rateName + ')...');

    // Verify we have a non-completed reserve session bound to this calendar/date
    const { welcome, ratesResp } = await ensureFreshSessionForBooking(calendarId, date, idToken);
    if (!ratesResp || ratesResp.failReason || !ratesResp.rates) {
      setStatus('Could not re-verify rates for ' + date + ' (' + ((ratesResp && ratesResp.failReason) || 'error') + '). Retrying.');
      return false;
    }
    const freshRates = Object.values(ratesResp.rates);
    const freshRate = freshRates.find(r => r.inventoryTreeRateMiniID === targetRate.inventoryTreeRateMiniID) ||
      freshRates.find(r => rateMatches(r, state));
    if (!freshRate || freshRate.rateStatus !== 'Available') {
      setStatus(date + ' (' + targetRate.rateName + ') sold out before hold. Continuing to watch.');
      return false;
    }

    // 1. Select rate (creates the timed reservation hold)
    const sel = await apiPost(RESERVE_API, '/select-rate', {
      cognitoIDToken: idToken,
      inventoryTreeRateMiniID: freshRate.inventoryTreeRateMiniID,
    }, welcome.token);
    if (sel && sel.failReason) {
      setStatus('Could not hold ' + date + ': ' + sel.failReason + '. Continuing to watch.');
      return false;
    }

    // 2. Attach saved vehicle plate (or skip if none selected)
    const plate = state.plate || '';
    let plateAttached = false;
    try {
      const pl = await apiPost(RESERVE_API, '/plate', {
        plate: plate || null,
        plateEntrySkipped: !plate,
      }, welcome.token);
      if (!pl || !pl.failReason) plateAttached = true;
    } catch (e) {
      console.warn('[stevens parking helper] /plate failed:', e);
    }

    // 3. Read checkout details (payment guard)
    let checkout = null;
    try {
      checkout = await apiPost(RESERVE_API, '/checkout', {}, welcome.token);
    } catch (e) {
      console.warn('[stevens parking helper] /checkout failed:', e);
    }

    // Hold is now active; disarm so we never book twice
    save({ armed: false });
    paintArmButton(false);
    sessionStorage.setItem(WELCOME_KEY, JSON.stringify(welcome));

    const [year, month, day] = date.split('-');
    const dateBase = '/qr/' + QR_ID + '/reserve/' + welcome.epochTime +
      '/calendars/' + encodeURIComponent(calendarId) +
      '/dates/' + year + '/' + month + '/' + day;

    const tx = checkout && !checkout.failReason ? checkout.transactionDetails : null;
    const amountDue = tx ? Number(tx.amountDue) : NaN;
    const isFree = Number.isFinite(amountDue) && amountDue === 0;
    const needsCard = !tx ||
      tx.paymentFlow === 'SetupIntent' ||
      !!tx.reservationNoShowFeeConfig ||
      !!tx.reservationDepositConfig;

    if (state.autoCheckout !== false && isFree && !needsCard && plateAttached) {
      save({
        checkingOut: { date: date, rateName: freshRate.rateName },
        held: null,
      });
      setStatus('Spot held for ' + date + ' (' + freshRate.rateName + ', $0.00). Completing checkout...');
      notify('Stevens Pass spot found for ' + date, 'Completing $0.00 checkout for ' + freshRate.rateName + '...');
      location.href = location.origin + dateBase + '/checkout';
      return true;
    }

    const priceText = Number.isFinite(amountDue) ? formatPrice(amountDue) : formatPrice(freshRate.finalPrice);
    const reason = !plateAttached
      ? 'Select your vehicle plate and finish checkout.'
      : state.autoCheckout === false
        ? 'Auto-checkout is off.'
        : !isFree
          ? 'Spot costs ' + priceText + '.'
          : 'Card authorization / policy agreement is required.';

    save({
      held: {
        date: date,
        rateName: freshRate.rateName,
        priceText: priceText,
        reason: reason,
        holdUntil: (checkout && checkout.reservationHoldReleaseDateTime) || null,
      },
      checkingOut: null,
    });
    notify('Stevens Pass parking HELD for ' + date, freshRate.rateName + ' (' + priceText + '). ' + reason);
    location.href = location.origin + dateBase + (plateAttached ? '/cart/' : '/vehicles');
    return true;
  }

  async function poll() {
    clearTimeout(pollTimer);
    if (pollingNow) return;
    const state = load();
    if (!state.armed) return;
    const dates = targetDates(state);
    if (!dates.length) {
      save({ armed: false });
      paintArmButton(false);
      setStatus('Disarmed (no dates configured).');
      return;
    }

    pollingNow = true;
    try {
      const idToken = await getCognitoIdToken(false);
      if (!idToken) {
        setStatus('Signed out — sign in again to resume watching. Retrying in ' + POLL_SECONDS + 's.');
        pollTimer = setTimeout(poll, POLL_SECONDS * 1000);
        return;
      }

      let calendarId = state.calendarId;
      if (!calendarId) {
        await loadAccountData(false);
        calendarId = load().calendarId;
      }
      if (!calendarId) {
        setStatus('No Stevens Pass booking calendar found. Retrying in ' + POLL_SECONDS + 's.');
        pollTimer = setTimeout(poll, POLL_SECONDS * 1000);
        return;
      }

      // Group target dates by YYYY-MM so each month is queried once
      const byMonth = {};
      dates.forEach(d => {
        const m = d.slice(0, 7);
        (byMonth[m] = byMonth[m] || []).push(d);
      });

      const notes = [];
      for (const month of Object.keys(byMonth)) {
        const { data: avail } = await reservePost('/calendar-availability', {
          bookingCalendarID: calendarId,
          cognitoIDToken: idToken,
          month: month,
        });
        if (!avail || avail.failReason) {
          throw new Error('availability: ' + ((avail && avail.failReason) || 'empty response'));
        }
        const map = avail.availability || {};
        for (const d of byMonth[month]) {
          const st = map[d] && map[d].availabilityStatus;
          if (st !== 'Available') {
            notes.push(d + ': ' + (st || 'Unavailable'));
            continue;
          }
          // Date shows Available — check its specific rates
          const { data: ratesResp } = await reservePost('/calendar-rates', {
            cognitoIDToken: idToken,
            dateOnly: d,
          });
          if (!ratesResp || ratesResp.failReason || !ratesResp.rates) {
            notes.push(d + ': rate check failed');
            continue;
          }
          const allRates = Object.values(ratesResp.rates);
          const matching = allRates
            .filter(r => rateMatches(r, state))
            .sort((a, b) => Number(a.finalPrice || 0) - Number(b.finalPrice || 0));

          if (matching.length) {
            const grabbed = await grabRate(calendarId, d, matching[0], idToken);
            if (grabbed) return;
          } else {
            const openSummary = allRates
              .filter(r => r.rateStatus === 'Available')
              .map(r => r.rateName + ' (' + formatPrice(r.finalPrice) + ')')
              .join(', ');
            notes.push(d + ': ' + (openSummary ? 'only ' + openSummary + ' [skipped]' : 'no matching rates'));
          }
        }
      }

      setStatus(notes.join(' | ') + ' — checked ' + new Date().toLocaleTimeString() + '.');
    } catch (e) {
      setStatus('Check failed (' + e.message + '). Retrying in ' + POLL_SECONDS + 's.');
      console.error('[stevens parking helper] poll error:', e);
    } finally {
      pollingNow = false;
    }

    if (load().armed) {
      pollTimer = setTimeout(poll, POLL_SECONDS * 1000);
    }
  }

  // --- Post-navigation handlers (SPA route observer) ---------------------------
  let lastPath = '';

  function highlightPrimaryButton() {
    const buttons = Array.from(document.querySelectorAll('button'))
      .filter(b => !b.closest('#spphPanel') && !b.classList.contains('promo-code--trigger'));
    const btn = buttons.find(b => /checkout|confirm reservation|continue/i.test(b.textContent || '')) ||
      buttons.find(b => b.type === 'submit');
    if (btn) {
      btn.style.outline = '4px solid #ff0';
      btn.style.boxShadow = '0 0 16px #f00';
      btn.scrollIntoView({ block: 'center' });
    }
  }

  function handleRouteChange() {
    if (!isStevensPassContext()) return;
    buildPanel();
    const path = location.pathname;
    if (path === lastPath) return;
    lastPath = path;

    if (!accountLoaded) loadAccountData(false);

    const state = load();

    if ((path.endsWith('/confirmation') || path.endsWith('/payment-complete')) && state.checkingOut) {
      const info = state.checkingOut;
      save({ checkingOut: null });
      setStatus('Reserved ' + info.date + ' (' + info.rateName + ')! Checkout complete.');
      notify('Stevens Pass parking reserved for ' + info.date, info.rateName + ' — checkout complete.');
      return;
    }

    if (path.endsWith('/checkout') && state.checkingOut) {
      const info = state.checkingOut;
      setStatus('Completing checkout for ' + info.date + ' (' + info.rateName + ')...');
      setTimeout(() => {
        const cur = load();
        if (location.pathname.endsWith('/checkout') && cur.checkingOut) {
          save({ checkingOut: null });
          highlightPrimaryButton();
          setStatus('Action needed on checkout for ' + info.date + ' (' + info.rateName + '). Finish manually before the hold expires.');
          notify('Finish Stevens Pass checkout for ' + info.date, 'Complete the checkout form in your browser now.');
        }
      }, 8000);
      return;
    }

    if ((path.endsWith('/cart/') || path.endsWith('/cart') || path.endsWith('/vehicles')) && state.held) {
      const info = state.held;
      save({ held: null });
      const until = info.holdUntil ? ' Hold expires ' + new Date(info.holdUntil).toLocaleTimeString() + '.' : '';
      setStatus('HELD ' + info.date + ': ' + info.rateName + ' (' + info.priceText + '). ' + info.reason + until);
      setTimeout(highlightPrimaryButton, 1200);
      return;
    }

    if (state.armed) {
      setStatus('Armed. Watching ' + targetDates(state).join(', ') + '...');
      poll();
    } else {
      setStatus('Disarmed. Pick dates & click Arm.');
    }
  }

  // Watch SPA navigations (React / TanStack Router uses pushState / replaceState)
  const origPush = history.pushState;
  const origReplace = history.replaceState;
  history.pushState = function () {
    const r = origPush.apply(this, arguments);
    setTimeout(handleRouteChange, 150);
    return r;
  };
  history.replaceState = function () {
    const r = origReplace.apply(this, arguments);
    setTimeout(handleRouteChange, 150);
    return r;
  };
  window.addEventListener('popstate', () => setTimeout(handleRouteChange, 150));

  // Initial check (plus a short retry in case the user finishes signing in)
  handleRouteChange();
  setInterval(() => {
    if (!panelEl && isStevensPassContext()) handleRouteChange();
    else if (panelEl && !accountLoaded && findCognitoSession()) loadAccountData(false);
  }, 3000);
})();
