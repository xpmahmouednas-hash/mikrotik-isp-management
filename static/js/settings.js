(function () {
  'use strict';
  var routerForm = App.$('#router-form'), alertsForm = App.$('#alerts-form'), generalForm = App.$('#general-form');
  var ROLE = { admin: 'مدير', operator: 'مشغّل', viewer: 'مشاهد' };

  function result(el, ok, html) { el.innerHTML = '<div class="alert alert-' + (ok ? 'success' : 'danger') + ' py-2 mb-0">' + html + '</div>'; }
  function setForm(form, data) {
    Object.keys(data).forEach(function (k) {
      var el = form.elements[k];
      if (!el) return;
      if (el.type === 'checkbox') el.checked = !!data[k] && data[k] !== '0';
      else el.value = data[k] === null ? '' : data[k];
    });
  }

  /* ---------------------------------------------------------- router */
  function syncSsl() { App.$('#ssl-opts').classList.toggle('d-none', !routerForm.elements.use_ssl.checked); }
  routerForm.elements.use_ssl.addEventListener('change', function () {
    var p = routerForm.elements.port;
    if (this.checked && Number(p.value) === 8728) p.value = 8729;
    if (!this.checked && Number(p.value) === 8729) p.value = 8728;
    syncSsl();
  });
  async function loadRouter() {
    var r = await App.api('/api/settings/router');
    if (r.data) {
      setForm(routerForm, r.data);
      App.$('#router-pw-hint').textContent = r.data.has_password ? '(محفوظة ومشفّرة — اتركها فارغة دون تغيير)' : '';
    }
    syncSsl();
  }
  App.$('#test-router').addEventListener('click', async function (ev) {
    var out = App.$('#router-result');
    try {
      var r = await App.busy(ev.currentTarget, function () { return App.api('/api/router/test-connection', { method: 'POST', body: App.formData(routerForm) }); });
      var d = r.data;
      result(out, true, 'تم الاتصال بنجاح · الراوتر: <strong>' + App.esc(d.identity) + '</strong> · RouterOS ' + App.esc(d.version) + ' · ' + App.esc(d.board) + ' · زمن الاستجابة ' + App.fmtNum(d.latency_ms) + ' م.ث');
    } catch (e) { result(out, false, App.esc(e.message)); }
  });
  routerForm.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    try {
      await App.api('/api/settings/router', { method: 'PUT', body: App.formData(routerForm) });
      routerForm.elements.password.value = ''; App.ok('تم حفظ إعدادات الراوتر'); loadRouter();
    } catch (e) { App.fail(e); }
  });

  /* ---------------------------------------------------------- alerts */
  var kinds = {};
  async function loadAlerts() {
    var s = (await App.api('/api/notifications/settings')).data;
    kinds = s.alert_kinds;
    App.$('#alert-kinds').innerHTML = Object.keys(kinds).map(function (k) {
      return '<div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" name="alert_' + k + '" id="alert_' + k + '"><label class="form-check-label" for="alert_' + k + '">' + App.esc(kinds[k]) + '</label></div>';
    }).join('');
    setForm(alertsForm, s);
    App.$('#tg-hint').textContent = s.tg_has_token ? '(محفوظ ومشفّر)' : '';
    App.$('#smtp-hint').textContent = s.smtp_has_password ? '(محفوظة ومشفّرة)' : '';
    setForm(generalForm, { currency: s.currency, ai_model: s.ai_model });
    loadAISettings();
  }
  alertsForm.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    try {
      await App.api('/api/notifications/settings', { method: 'PUT', body: App.formData(alertsForm) });
      alertsForm.elements.tg_token.value = ''; alertsForm.elements.smtp_password.value = '';
      App.ok('تم حفظ إعدادات التنبيهات'); loadAlerts();
    } catch (e) { App.fail(e); }
  });
  App.$('#test-alerts').addEventListener('click', async function (ev) {
    try {
      var r = await App.busy(ev.currentTarget, function () { return App.api('/api/notifications/test', { method: 'POST' }); });
      App.$('#alerts-result').innerHTML = '<div class="alert alert-info py-2 mb-0">تيليجرام: ' + App.esc(r.data.telegram) + ' · البريد: ' + App.esc(r.data.email) + '<br>احفظ الإعدادات أولاً قبل الاختبار.</div>';
    } catch (e) { App.fail(e); }
  });
  async function loadAISettings() {
    try {
      var r = await App.api('/api/settings/ai');
      generalForm.elements.ai_model.value = r.data.model || 'gpt-4o-mini';
      App.$('#ai-key-state').innerHTML = r.data.configured ? '<span class="badge text-bg-success">المفتاح مضبوط · ' + App.esc(r.data.source) + '</span>' : '<span class="badge text-bg-secondary">لا يوجد مفتاح مضبوط</span>';
    } catch (e) { App.$('#ai-key-state').textContent = e.message; }
  }
  App.$('#test-ai-key').addEventListener('click', async function (ev) {
    var key = generalForm.elements.api_key.value.trim();
    try {
      var r = await App.busy(ev.currentTarget, function () { return App.api('/api/settings/ai/test', { method: 'POST', body: { api_key: key, model: generalForm.elements.ai_model.value } }); });
      result(App.$('#ai-result'), true, 'نجح الاتصال بالمزود · النموذج: ' + App.esc(r.data.model));
    } catch (e) { result(App.$('#ai-result'), false, App.esc(e.message)); }
  });
  App.$('#clear-ai-key').addEventListener('click', async function () {
    if (!(await App.confirm('حذف مفتاح API المحفوظ؟', 'حذف المفتاح'))) return;
    try { await App.api('/api/settings/ai', { method: 'PUT', body: { clear_key: true, model: generalForm.elements.ai_model.value } }); generalForm.elements.api_key.value = ''; await loadAISettings(); App.ok('تم حذف المفتاح المحفوظ'); }
    catch (e) { App.fail(e); }
  });
  generalForm.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    try {
      await App.api('/api/notifications/settings', { method: 'PUT', body: { currency: generalForm.elements.currency.value } });
      await App.api('/api/settings/ai', { method: 'PUT', body: { api_key: generalForm.elements.api_key.value, model: generalForm.elements.ai_model.value } });
      generalForm.elements.api_key.value = ''; await loadAISettings(); App.ok('تم حفظ العملة وإعدادات الذكاء الاصطناعي');
    }
    catch (e) { App.fail(e); }
  });

  /* ---------------------------------------------------------- backups */
  async function loadBackups() {
    var r = await App.api('/api/settings/backups');
    App.$('#backup-body').innerHTML = r.data.length ? r.data.map(function (b) {
      return '<tr><td class="mono">' + App.esc(b.name) + '</td><td>' + App.fmtBytes(b.size) + '</td><td>' + App.esc(App.fmtDate(b.modified)) + '</td><td class="text-nowrap">' +
        '<a class="btn btn-sm btn-outline-secondary" href="/api/settings/backups/' + encodeURIComponent(b.name) + '"><i class="bi bi-download"></i> تنزيل</a> ' +
        '<button type="button" class="btn btn-sm btn-outline-danger" data-restore="' + App.esc(b.name) + '"><i class="bi bi-arrow-counterclockwise"></i> استعادة</button></td></tr>';
    }).join('') : '<tr><td colspan="4" class="text-center text-body-secondary py-3">لا توجد نسخ احتياطية</td></tr>';
  }
  App.$('#make-backup').addEventListener('click', async function (ev) {
    try { await App.busy(ev.currentTarget, function () { return App.api('/api/settings/backups', { method: 'POST' }); }); App.ok('تم إنشاء النسخة الاحتياطية'); loadBackups(); }
    catch (e) { App.fail(e); }
  });
  App.$('#backup-body').addEventListener('click', async function (ev) {
    var b = ev.target.closest('button[data-restore]');
    if (!b || !(await App.confirm('استعادة النسخة ' + b.dataset.restore + '؟ ستُستبدل كل البيانات الحالية (تُحفظ نسخة أمان تلقائياً).', 'استعادة'))) return;
    try {
      var r = await App.api('/api/settings/backups/restore', { method: 'POST', body: { name: b.dataset.restore } });
      App.ok('تمت الاستعادة. نسخة الأمان: ' + r.data.safety_backup); loadBackups(); loadRouter(); loadAdmins();
    } catch (e) { App.fail(e); }
  });
  App.$('#restore-upload').addEventListener('submit', async function (ev) {
    ev.preventDefault();
    if (!(await App.confirm('استعادة قاعدة البيانات من الملف المرفوع؟ ستُستبدل كل البيانات الحالية (تُحفظ نسخة أمان تلقائياً).', 'استعادة'))) return;
    try {
      var r = await App.api('/api/settings/backups/restore', { method: 'POST', body: new FormData(ev.target) });
      ev.target.reset(); App.ok('تمت الاستعادة. نسخة الأمان: ' + r.data.safety_backup); loadBackups(); loadRouter(); loadAdmins();
    } catch (e) { App.fail(e); }
  });

  /* ----------------------------------------------------------- admins */
  var admins = [];
  async function loadAdmins() {
    admins = (await App.api('/api/settings/admins')).data;
    App.$('#admins-body').innerHTML = admins.map(function (a) {
      return '<tr><td class="fw-semibold">' + App.esc(a.username) + '</td><td><select class="form-select form-select-sm w-auto" data-role-for="' + a.id + '">' +
        Object.keys(ROLE).map(function (r) { return '<option value="' + r + '"' + (a.role === r ? ' selected' : '') + '>' + ROLE[r] + '</option>'; }).join('') +
        '</select></td><td>' + (a.active ? '<span class="badge text-bg-success">مفعّل</span>' : '<span class="badge text-bg-secondary">معطّل</span>') +
        '</td><td>' + App.esc(App.fmtDay(a.created_at)) + '</td><td class="text-nowrap">' +
        '<button type="button" class="btn btn-sm btn-outline-warning" data-act="toggle" data-id="' + a.id + '">' + (a.active ? 'تعطيل' : 'تفعيل') + '</button> ' +
        '<button type="button" class="btn btn-sm btn-outline-secondary" data-act="password" data-id="' + a.id + '">كلمة مرور جديدة</button> ' +
        '<button type="button" class="btn btn-sm btn-outline-danger" data-act="delete" data-id="' + a.id + '">حذف</button></td></tr>';
    }).join('');
  }
  App.$('#admin-form').addEventListener('submit', async function (ev) {
    ev.preventDefault();
    try { await App.api('/api/settings/admins', { method: 'POST', body: App.formData(ev.target) }); ev.target.reset(); App.ok('تمت إضافة المشرف'); loadAdmins(); }
    catch (e) { App.fail(e); }
  });
  App.$('#admins-body').addEventListener('change', async function (ev) {
    var sel = ev.target.closest('select[data-role-for]');
    if (!sel) return;
    try { await App.api('/api/settings/admins/' + sel.dataset.roleFor, { method: 'PUT', body: { role: sel.value } }); App.ok('تم تغيير الدور'); }
    catch (e) { App.fail(e); loadAdmins(); }
  });
  App.$('#admins-body').addEventListener('click', async function (ev) {
    var b = ev.target.closest('button[data-act]');
    if (!b) return;
    var a = admins.find(function (x) { return String(x.id) === b.dataset.id; });
    try {
      if (b.dataset.act === 'toggle') { await App.api('/api/settings/admins/' + a.id, { method: 'PUT', body: { active: !a.active } }); App.ok('تم التحديث'); }
      else if (b.dataset.act === 'password') {
        var pw = window.prompt('كلمة المرور الجديدة للمستخدم ' + a.username + ' (8 أحرف على الأقل):');
        if (!pw) return;
        await App.api('/api/settings/admins/' + a.id, { method: 'PUT', body: { password: pw } }); App.ok('تم تغيير كلمة المرور');
      } else if (b.dataset.act === 'delete') {
        if (!(await App.confirm('حذف المشرف ' + a.username + '؟', 'حذف'))) return;
        await App.api('/api/settings/admins/' + a.id, { method: 'DELETE' }); App.ok('تم الحذف');
      }
      loadAdmins();
    } catch (e) { App.fail(e); }
  });

  Promise.all([loadRouter(), loadAlerts(), loadBackups(), loadAdmins()]).catch(App.fail);
})();
