(function () {
  'use strict';
  var rows = [], profiles = [], editing = null, renewing = null, detailRow = null;
  var body = App.$('#users-body');
  var userForm = App.$('#user-form');

  function profileByName(name) { return profiles.find(function (p) { return p.name === name; }); }

  function visible() {
    var q = App.norm(App.$('#search').value.trim());
    var st = App.$('#status-filter').value;
    return rows.filter(function (u) {
      if (st && u.status !== st) return false;
      if (!q) return true;
      return App.norm([u.name, u.customer_name, u.phone, u.mac_address, u.ip, u.comment, u.profile].join(' ')).indexOf(q) !== -1;
    });
  }

  function btn(action, id, icon, title, cls) {
    return '<button type="button" class="btn btn-sm btn-outline-' + cls + '" data-action="' + action + '" data-id="' + App.esc(id) + '" title="' + title + '" aria-label="' + title + '"><i class="bi bi-' + icon + '"></i></button>';
  }

  function render() {
    var list = visible();
    App.$('#count').textContent = App.fmtNum(list.length);
    if (!list.length) { body.innerHTML = '<tr><td colspan="10" class="text-center text-body-secondary py-4">لا توجد نتائج</td></tr>'; return; }
    var op = App.can('operator');
    body.innerHTML = list.map(function (u) {
      var actions = btn('details', u.id, 'info-circle', 'تفاصيل', 'secondary');
      if (op) {
        actions += ' ' + btn('edit', u.id, 'pencil', 'تعديل', 'primary') + ' ' + btn('renew', u.id, 'arrow-repeat', 'تجديد', 'success') +
          ' ' + btn('toggle', u.id, u.disabled ? 'play-circle' : 'pause-circle', u.disabled ? 'تفعيل' : 'تعطيل', 'warning') +
          (u.online ? ' ' + btn('kick', u.id, 'plug', 'فصل', 'dark') : '') + ' ' + btn('delete', u.id, 'trash', 'حذف', 'danger');
      }
      return '<tr><td><div class="fw-semibold">' + App.esc(u.name) + '</div><div class="small text-body-secondary wrap">' + App.esc(u.customer_name) + '</div></td>' +
        '<td>' + App.esc(u.profile) + '</td><td>' + App.badge(u.status) + '</td>' +
        '<td class="mono">' + App.esc(u.mac_address || '—') + '<br>' + App.esc(u.ip || '—') + '</td>' +
        '<td>' + App.fmtBytes(u.upload) + '<br>' + App.fmtBytes(u.download) + '</td>' +
        '<td>' + App.fmtBytes(u.total_bytes) + '</td><td>' + App.esc(u.uptime) + '</td>' +
        '<td>' + App.esc(App.fmtDay(u.expiry_date)) + '</td><td>' + App.fmtMoney(u.price, u.currency) + '</td>' +
        '<td class="text-nowrap">' + actions + '</td></tr>';
    }).join('');
  }

  async function loadProfiles() {
    var r = await App.api('/api/hotspot/profiles');
    profiles = r.data.filter(function (p) { return p.on_router; });
  }

  async function load(force) {
    var r = await App.api('/api/hotspot/users' + (force ? '?force=1' : ''));
    rows = r.data; App.setRouter(true); render();
  }

  var ctl = App.autoRefresh(async function () { if (!profiles.length) await loadProfiles(); await load(false); }, 30000);
  async function reload() { await load(true); }

  App.$('#search').addEventListener('input', render);
  App.$('#status-filter').addEventListener('change', render);

  /* ----------------------------------------------------- add / edit */
  function hint(select, el) {
    var p = profileByName(select.value);
    el.textContent = p && p.price !== null ? 'السعر: ' + App.fmtMoney(p.price, p.currency) + ' · المدة: ' + App.fmtNum(p.duration_days) + ' يوم' : 'لا يوجد سعر لهذه الباقة بعد (حدده من صفحة الباقات)';
    return p;
  }
  function syncSubscribe() {
    var p = hint(userForm.elements.profile, App.$('#profile-hint'));
    var box = userForm.elements.subscribe;
    if (!editing) { box.disabled = !p || p.price === null; if (box.disabled) box.checked = false; }
    App.$('#pay-fields').classList.toggle('d-none', !box.checked || !!editing);
  }
  userForm.elements.profile.addEventListener('change', function () {
    var p = profileByName(this.value);
    if (!editing && p && p.price !== null) userForm.elements.subscribe.checked = true;
    syncSubscribe();
  });
  userForm.elements.subscribe.addEventListener('change', syncSubscribe);

  async function openUser(u) {
    if (!profiles.length) await loadProfiles();
    editing = u || null;
    userForm.reset();
    var sel = userForm.elements.profile;
    sel.innerHTML = App.profileOptions(profiles, u ? u.profile : '');
    App.$('#user-modal-title').textContent = u ? 'تعديل المستخدم ' + u.name : 'إضافة مستخدم';
    userForm.elements.username.readOnly = !!u;
    userForm.elements.password.required = !u;
    App.$('#pw-label').textContent = u ? 'كلمة مرور جديدة (اتركها فارغة بدون تغيير)' : 'كلمة المرور';
    App.$('#subscribe-box').classList.toggle('d-none', !!u);
    if (u) {
      ['username', 'customer_name', 'phone', 'comment', 'notes'].forEach(function (k) { userForm.elements[k].value = u[k === 'username' ? 'name' : k] || ''; });
      userForm.elements.mac_address.value = u.bound_mac || '';
    } else { userForm.elements.subscribe.checked = false; }
    syncSubscribe();
    App.modal('userModal').show();
  }

  userForm.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var d = App.formData(userForm);
    var submit = userForm.querySelector('[type=submit]');
    try {
      await App.busy(submit, async function () {
        if (editing) {
          var payload = { profile: d.profile, mac_address: d.mac_address, comment: d.comment, customer_name: d.customer_name, phone: d.phone, notes: d.notes };
          if (d.password) payload.password = d.password;
          await App.api('/api/hotspot/users/' + encodeURIComponent(editing.id), { method: 'PUT', body: payload });
          App.ok('تم تحديث المستخدم');
        } else {
          d.subscribe = !!d.subscribe;
          var r = await App.api('/api/hotspot/users', { method: 'POST', body: d });
          App.ok('تمت إضافة المستخدم' + (r.data.invoice ? ' وأُصدرت الفاتورة ' + r.data.invoice : ''));
        }
      });
      App.modal('userModal').hide(); await reload();
    } catch (e) { App.fail(e); }
  });
  App.$('#add-user').addEventListener('click', function () { openUser(null).catch(App.fail); });

  /* ------------------------------------------------------------ renew */
  var renewForm = App.$('#renew-form');
  renewForm.elements.profile.addEventListener('change', function () {
    var p = hint(this, App.$('#renew-hint'));
    if (p && p.price !== null) renewForm.elements.paid_amount.value = p.price;
  });
  async function openRenew(u) {
    if (!profiles.length) await loadProfiles();
    renewing = u; renewForm.reset();
    App.$('#renew-name').textContent = u.name;
    renewForm.elements.profile.innerHTML = App.profileOptions(profiles, u.profile);
    var p = hint(renewForm.elements.profile, App.$('#renew-hint'));
    renewForm.elements.paid_amount.value = p && p.price !== null ? p.price : 0;
    App.modal('renewModal').show();
  }
  renewForm.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    try {
      var r = await App.busy(renewForm.querySelector('[type=submit]'), function () {
        return App.api('/api/hotspot/users/' + encodeURIComponent(renewing.id) + '/renew', { method: 'POST', body: App.formData(renewForm) });
      });
      App.modal('renewModal').hide();
      App.ok('تم التجديد حتى ' + App.fmtDay(r.data.end_date)); await reload();
    } catch (e) { App.fail(e); }
  });

  /* ---------------------------------------------------------- details */
  function openDetails(u) {
    detailRow = u;
    var fields = [['اسم المستخدم', u.name], ['العميل', u.customer_name], ['الهاتف', u.phone], ['الباقة', u.profile],
      ['الحالة', App.badge(u.status), true], ['MAC المربوط', u.bound_mac], ['MAC الحالي', u.current_mac], ['IP', u.ip],
      ['الرفع', App.fmtBytes(u.upload)], ['التحميل', App.fmtBytes(u.download)], ['الإجمالي', App.fmtBytes(u.total_bytes)],
      ['مدة الاتصال', u.uptime], ['بداية الاشتراك', App.fmtDate(u.start_date)], ['نهاية الاشتراك', App.fmtDate(u.expiry_date)],
      ['السعر', App.fmtMoney(u.price, u.currency)], ['ملاحظة الراوتر', u.comment], ['ملاحظات العميل', u.notes]];
    App.$('#details-body').innerHTML = fields.map(function (f) {
      return '<dt class="col-5">' + f[0] + '</dt><dd class="col-7">' + (f[2] ? f[1] : App.esc(f[1] || '—')) + '</dd>';
    }).join('');
    var pw = App.$('#pw-value'); pw.classList.add('d-none'); pw.textContent = '';
    App.modal('detailsModal').show();
  }
  var revealTimer = null;
  App.$('#reveal-pw').addEventListener('click', async function () {
    try {
      var r = await App.api('/api/hotspot/users/' + encodeURIComponent(detailRow.id) + '/password', { method: 'POST' });
      var pw = App.$('#pw-value'); pw.textContent = r.data.password || '(فارغة)'; pw.classList.remove('d-none');
      clearTimeout(revealTimer);
      revealTimer = setTimeout(function () { pw.textContent = ''; pw.classList.add('d-none'); }, 10000);
    } catch (e) { App.fail(e); }
  });

  /* ----------------------------------------------------- row actions */
  body.addEventListener('click', async function (ev) {
    var b = ev.target.closest('button[data-action]');
    if (!b) return;
    var u = rows.find(function (x) { return x.id === b.dataset.id; });
    if (!u) return;
    var id = encodeURIComponent(u.id);
    try {
      switch (b.dataset.action) {
        case 'details': openDetails(u); break;
        case 'edit': await openUser(u); break;
        case 'renew': await openRenew(u); break;
        case 'toggle':
          if (await App.confirm((u.disabled ? 'تفعيل' : 'تعطيل') + ' المستخدم ' + u.name + '؟')) {
            await App.api('/api/hotspot/users/' + id, { method: 'PUT', body: { disabled: !u.disabled } });
            App.ok('تم تحديث الحالة'); await reload();
          } break;
        case 'kick':
          if (await App.confirm('فصل جلسات المستخدم ' + u.name + ' الآن؟', 'فصل')) {
            await App.api('/api/hotspot/users/' + id + '/disconnect', { method: 'POST' });
            App.ok('تم فصل المستخدم'); await reload();
          } break;
        case 'delete':
          if (await App.confirm('حذف المستخدم ' + u.name + ' نهائياً من الراوتر؟ سجل الفواتير والمدفوعات يبقى محفوظاً.', 'حذف')) {
            await App.api('/api/hotspot/users/' + id, { method: 'DELETE' });
            App.ok('تم حذف المستخدم'); await reload();
          } break;
      }
    } catch (e) { App.fail(e); }
  });
  void ctl;
})();
