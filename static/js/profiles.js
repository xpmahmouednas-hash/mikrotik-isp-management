(function () {
  'use strict';
  var rows = [], current = null;
  var body = App.$('#profiles-body');
  var form = App.$('#price-form');

  function render() {
    if (!rows.length) { body.innerHTML = '<tr><td colspan="10" class="text-center text-body-secondary py-4">لا توجد باقات</td></tr>'; return; }
    body.innerHTML = rows.map(function (p, i) {
      var edit = App.can('operator') ? '<button type="button" class="btn btn-sm btn-outline-primary" data-i="' + i + '"><i class="bi bi-tag"></i> ' + (p.price === null ? 'تحديد السعر' : 'تعديل السعر') + '</button>' : '';
      return '<tr><td class="fw-semibold">' + App.esc(p.name) + (p.on_router ? '' : ' <span class="badge text-bg-warning">غير موجودة على الراوتر</span>') + '</td>' +
        '<td class="mono">' + App.esc(p.rate_limit || '—') + '</td><td>' + App.esc(p.shared_users || '—') + '</td>' +
        '<td>' + App.esc(p.session_timeout || '—') + '</td><td>' + App.esc(p.idle_timeout || '—') + '</td><td>' + App.esc(p.keepalive_timeout || '—') + '</td>' +
        '<td>' + App.fmtNum(p.users_count) + '</td><td>' + (p.price === null ? '<span class="text-body-secondary">غير محدد</span>' : App.fmtMoney(p.price, p.currency)) + '</td>' +
        '<td>' + (p.duration_days ? App.fmtNum(p.duration_days) + ' يوم' : '—') + '</td><td>' + edit + '</td></tr>';
    }).join('');
  }

  async function load(force) {
    var r = await App.api('/api/hotspot/profiles' + (force ? '?force=1' : ''));
    rows = r.data;
    var box = App.$('#profiles-alert');
    if (r.meta.router_error && r.meta.source !== 'snapshot') { box.textContent = 'تعذر قراءة الباقات من الراوتر: ' + r.meta.router_error; box.classList.remove('d-none'); App.setRouter(false); }
    else { box.classList.add('d-none'); App.setRouter(true); }
    render();
  }

  App.autoRefresh(function () { return load(false); }, 30000);

  body.addEventListener('click', function (ev) {
    var b = ev.target.closest('button[data-i]');
    if (!b) return;
    current = rows[Number(b.dataset.i)];
    form.reset();
    App.$('#price-name').textContent = current.name;
    form.elements.price.value = current.price === null ? '' : current.price;
    form.elements.currency.value = current.currency || App.currency;
    form.elements.duration_days.value = current.duration_days || 30;
    App.modal('priceModal').show();
  });

  form.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var d = App.formData(form);
    try {
      await App.busy(form.querySelector('[type=submit]'), async function () {
        if (current.price_id) await App.api('/api/hotspot/profiles/prices/' + current.price_id, { method: 'PUT', body: d });
        else { d.name = current.name; await App.api('/api/hotspot/profiles/prices', { method: 'POST', body: d }); }
      });
      App.modal('priceModal').hide(); App.ok('تم حفظ السعر'); await load(true);
    } catch (e) { App.fail(e); }
  });
})();
