/* Shared helpers: API client, formatting, toasts, auto refresh, theme, sidebar, notifications. */
(function () {
  'use strict';
  var meta = document.querySelector('meta[name="csrf-token"]');
  var CSRF = meta ? meta.content : '';
  var RANK = { viewer: 1, operator: 2, admin: 3 };
  var App = (window.App = {});

  App.role = document.body.dataset.role || 'viewer';
  App.currency = document.body.dataset.currency || 'EGP';
  App.can = function (r) { return (RANK[App.role] || 0) >= RANK[r]; };
  App.$ = function (s, root) { return (root || document).querySelector(s); };
  App.$$ = function (s, root) { return Array.prototype.slice.call((root || document).querySelectorAll(s)); };

  App.esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };

  /* ------------------------------------------------------------ API */
  App.api = async function (url, opts) {
    opts = opts || {};
    var method = (opts.method || 'GET').toUpperCase();
    var headers = { Accept: 'application/json' };
    var body = opts.body;
    if (body !== undefined && !(body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(body);
    }
    if (method !== 'GET') headers['X-CSRF-Token'] = CSRF;
    var res;
    try {
      res = await fetch(url, { method: method, headers: headers, body: body, credentials: 'same-origin' });
    } catch (e) {
      App.setRouter(false);
      throw new Error('تعذر الاتصال بالخادم');
    }
    if (res.status === 401) { window.location.href = '/login'; throw new Error('انتهت الجلسة، سجّل الدخول من جديد'); }
    var json = null;
    try { json = await res.json(); } catch (e) { /* not JSON */ }
    if (!res.ok || !json || json.ok === false) {
      if (res.status === 503) App.setRouter(false);
      var err = new Error((json && json.error) || 'حدث خطأ غير متوقع');
      err.status = res.status;
      throw err;
    }
    return json;
  };

  /* ------------------------------------------------------ formatting */
  App.fmtBytes = function (n) {
    n = Number(n) || 0;
    var units = ['بايت', 'ك.ب', 'م.ب', 'ج.ب', 'ت.ب'], i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return n.toLocaleString('ar-EG', { maximumFractionDigits: i ? 2 : 0 }) + ' ' + units[i];
  };
  App.fmtMoney = function (v, cur) {
    if (v === null || v === undefined || v === '') return '—';
    try {
      return new Intl.NumberFormat('ar-EG', { style: 'currency', currency: cur || App.currency }).format(v);
    } catch (e) {
      return Number(v).toLocaleString('ar-EG') + ' ' + (cur || App.currency);
    }
  };
  App.fmtNum = function (v) { return Number(v || 0).toLocaleString('ar-EG'); };
  App.fmtDate = function (s) {
    if (!s) return '—';
    var d = new Date(String(s).replace(' ', 'T'));
    if (isNaN(d)) return String(s);
    return d.toLocaleString('ar-EG', { dateStyle: 'medium', timeStyle: 'short' });
  };
  App.fmtDay = function (s) {
    if (!s) return '—';
    var d = new Date(String(s).replace(' ', 'T'));
    return isNaN(d) ? String(s) : d.toLocaleDateString('ar-EG', { dateStyle: 'medium' });
  };
  App.norm = function (s) {
    return String(s == null ? '' : s).toLowerCase()
      .replace(/[ً-ٰٟـ]/g, '')
      .replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه');
  };

  var STATUS = {
    active: ['success', 'نشط'], offline: ['secondary', 'غير متصل'], expired: ['danger', 'منتهي'],
    near_expiry: ['warning', 'قارب على الانتهاء'], disabled: ['dark', 'معطّل'],
    unpaid: ['danger', 'غير مدفوعة'], partial: ['warning', 'مدفوعة جزئياً'], paid: ['success', 'مدفوعة'], void: ['secondary', 'ملغاة'],
    replaced: ['secondary', 'مستبدل بتجديد'], cancelled: ['secondary', 'ملغي'],
  };
  App.badge = function (status) {
    var s = STATUS[status] || ['secondary', status];
    return '<span class="badge badge-status text-bg-' + s[0] + '">' + App.esc(s[1]) + '</span>';
  };

  /* --------------------------------------------------------- toasts */
  App.toast = function (message, kind) {
    var box = App.$('#toasts');
    var el = document.createElement('div');
    el.className = 'toast align-items-center text-bg-' + (kind || 'success') + ' border-0';
    el.setAttribute('role', 'alert');
    var wrap = document.createElement('div');
    wrap.className = 'd-flex';
    var body = document.createElement('div');
    body.className = 'toast-body';
    body.textContent = message;
    var close = document.createElement('button');
    close.type = 'button'; close.className = 'btn-close btn-close-white m-auto me-2'; close.setAttribute('data-bs-dismiss', 'toast');
    close.setAttribute('aria-label', 'إغلاق');
    wrap.appendChild(body); wrap.appendChild(close); el.appendChild(wrap); box.appendChild(el);
    var t = new bootstrap.Toast(el, { delay: kind === 'danger' ? 7000 : 3500 });
    el.addEventListener('hidden.bs.toast', function () { el.remove(); });
    t.show();
  };
  App.ok = function (m) { App.toast(m, 'success'); };
  App.fail = function (e) { App.toast(e && e.message ? e.message : String(e), 'danger'); };

  App.modal = function (id) { return bootstrap.Modal.getOrCreateInstance(document.getElementById(id)); };

  App.confirm = function (message, okLabel) {
    return new Promise(function (resolve) {
      var el = document.getElementById('confirmModal');
      App.$('#confirm-text').textContent = message;
      App.$('#confirm-ok').textContent = okLabel || 'تأكيد';
      var modal = App.modal('confirmModal');
      var done = false;
      function finish(v) { if (done) return; done = true; cleanup(); resolve(v); }
      function onOk() { modal.hide(); finish(true); }
      function onHide() { finish(false); }
      function cleanup() { App.$('#confirm-ok').removeEventListener('click', onOk); el.removeEventListener('hidden.bs.modal', onHide); }
      App.$('#confirm-ok').addEventListener('click', onOk);
      el.addEventListener('hidden.bs.modal', onHide);
      modal.show();
    });
  };

  /* Disable a button while an async action runs. */
  App.busy = async function (btn, fn) {
    if (btn) btn.disabled = true;
    try { return await fn(); } finally { if (btn) btn.disabled = false; }
  };

  App.formData = function (form) {
    var out = {};
    new FormData(form).forEach(function (v, k) { out[k] = v; });
    App.$$('input[type=checkbox]', form).forEach(function (c) { out[c.name] = c.checked; });
    return out;
  };

  App.profileOptions = function (profiles, selected) {
    return profiles.map(function (p) {
      return '<option value="' + App.esc(p.name) + '"' + (p.name === selected ? ' selected' : '') + '>' + App.esc(p.name) + '</option>';
    }).join('');
  };

  /* ----------------------------------------------- router indicator */
  App.setRouter = function (ok, text) {
    var b = App.$('#router-badge');
    if (!b) return;
    b.className = 'badge text-bg-' + (ok ? 'success' : 'danger');
    b.innerHTML = '<i class="bi bi-hdd-network"></i> الراوتر: ' + (text || (ok ? 'متصل' : 'غير متصل'));
  };
  App.touch = function () {
    var el = App.$('#last-update');
    if (el) el.textContent = new Date().toLocaleTimeString('ar-EG');
  };

  /* --------------------------------------------------- auto refresh */
  App.autoRefresh = function (fn, interval) {
    interval = interval || 30000;
    var busy = false, timer = null;
    async function tick() {
      if (busy || document.hidden) return;      // never overlap requests; pause in background tabs
      busy = true;
      try { await fn(); App.touch(); }
      catch (e) { if (e.status !== 503) App.toast(e.message, 'danger'); }
      finally { busy = false; }
    }
    document.addEventListener('visibilitychange', function () { if (!document.hidden) tick(); });
    window.addEventListener('pagehide', function () { clearInterval(timer); });
    tick();
    timer = setInterval(tick, interval);
    return { refresh: tick };
  };

  /* ------------------------------------------------------ role UI */
  App.$$('.need-operator').forEach(function (el) { if (!App.can('operator')) el.classList.add('d-none'); });
  App.$$('.need-admin').forEach(function (el) { if (!App.can('admin')) el.classList.add('d-none'); });

  /* ------------------------------------------------------- shell */
  var toggle = App.$('#sidebar-toggle');
  if (toggle) {
    try { if (localStorage.getItem('sidebar') === 'collapsed' && window.innerWidth >= 992) document.body.classList.add('sidebar-collapsed'); } catch (e) { /* ignore */ }
    toggle.addEventListener('click', function () {
      if (window.innerWidth < 992) {
        document.body.classList.toggle('sidebar-open');
      } else {
        var c = document.body.classList.toggle('sidebar-collapsed');
        try { localStorage.setItem('sidebar', c ? 'collapsed' : 'open'); } catch (e) { /* ignore */ }
      }
    });
  }
  var themeBtn = App.$('#theme-toggle');
  function syncThemeIcon() {
    var dark = document.documentElement.getAttribute('data-bs-theme') === 'dark';
    if (themeBtn) themeBtn.innerHTML = '<i class="bi bi-' + (dark ? 'sun' : 'moon-stars') + '"></i>';
  }
  if (themeBtn) {
    syncThemeIcon();
    themeBtn.addEventListener('click', function () {
      var next = document.documentElement.getAttribute('data-bs-theme') === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-bs-theme', next);
      try { localStorage.setItem('theme', next); } catch (e) { /* ignore */ }
      syncThemeIcon();
      document.dispatchEvent(new CustomEvent('themechange'));
    });
  }

  var pwBtn = App.$('#open-password');
  if (pwBtn) {
    pwBtn.addEventListener('click', function () { App.modal('passwordModal').show(); });
    App.$('#password-form').addEventListener('submit', async function (ev) {
      ev.preventDefault();
      try {
        await App.api('/api/account/password', { method: 'POST', body: App.formData(ev.target) });
        ev.target.reset(); App.modal('passwordModal').hide(); App.ok('تم تغيير كلمة المرور');
      } catch (e) { App.fail(e); }
    });
  }

  /* ------------------------------------------------ notifications */
  var LEVEL = { info: 'info', warning: 'warning', critical: 'danger' };
  App.loadNotifications = async function () {
    try {
      var r = await App.api('/api/notifications?limit=10');
      var count = App.$('#notif-count');
      if (r.data.unread > 0) { count.textContent = r.data.unread > 99 ? '99+' : r.data.unread; count.classList.remove('d-none'); }
      else count.classList.add('d-none');
      var list = App.$('#notif-list');
      list.innerHTML = r.data.items.length ? r.data.items.map(function (n) {
        return '<div class="list-group-item' + (n.is_read ? '' : ' list-group-item-' + (LEVEL[n.level] || 'info')) + '">' +
          '<div class="fw-semibold small">' + App.esc(n.title) + '</div>' +
          '<div class="small">' + App.esc(n.message) + '</div>' +
          '<div class="text-body-secondary" style="font-size:.75rem">' + App.esc(App.fmtDate(n.created_at)) + '</div></div>';
      }).join('') : '<div class="list-group-item text-body-secondary small">لا توجد تنبيهات</div>';
    } catch (e) { /* notifications are best-effort */ }
  };
  var readBtn = App.$('#notif-read');
  if (readBtn) {
    readBtn.addEventListener('click', async function () {
      try { await App.api('/api/notifications/read-all', { method: 'POST' }); App.loadNotifications(); } catch (e) { App.fail(e); }
    });
    App.loadNotifications();
    setInterval(function () { if (!document.hidden) App.loadNotifications(); }, 60000);
  }
})();
