(function () {
  'use strict';
  var rows = [], profiles = [], current = null;
  var body = App.$('#inv-body');
  var invForm = App.$('#invoice-form'), payForm = App.$('#pay-form');

  function debounce(fn, ms) { var t; return function () { clearTimeout(t); t = setTimeout(fn, ms); }; }

  async function load() {
    var r = await App.api('/api/billing/invoices?q=' + encodeURIComponent(App.$('#search').value.trim()) + '&status=' + App.$('#status').value);
    rows = r.data;
    var op = App.can('operator'), admin = App.can('admin');
    body.innerHTML = rows.length ? rows.map(function (i) {
      var acts = '<a class="btn btn-sm btn-outline-secondary" href="/invoices/' + i.id + '/print" target="_blank" rel="noopener" title="طباعة / PDF"><i class="bi bi-printer"></i></a>';
      if (op && (i.status === 'unpaid' || i.status === 'partial')) acts += ' <button type="button" class="btn btn-sm btn-outline-success" data-action="pay" data-id="' + i.id + '"><i class="bi bi-cash"></i> دفعة</button>';
      if (admin && i.status === 'unpaid' && i.paid === 0) acts += ' <button type="button" class="btn btn-sm btn-outline-danger" data-action="void" data-id="' + i.id + '"><i class="bi bi-x-circle"></i></button>';
      return '<tr><td class="mono">' + App.esc(i.number) + '</td><td>' + App.esc(App.fmtDay(i.issue_date)) + '</td><td>' + App.esc(i.username) + '</td><td>' + App.esc(i.customer_name || '—') +
        '</td><td>' + App.esc(i.profile_name || '—') + '</td><td>' + App.fmtMoney(i.price) + '</td><td>' + App.fmtMoney(i.paid) + '</td><td>' + App.fmtMoney(i.remaining) +
        '</td><td>' + App.badge(i.status) + '</td><td class="text-nowrap">' + acts + '</td></tr>';
    }).join('') : '<tr><td colspan="10" class="text-center text-body-secondary py-4">لا توجد فواتير</td></tr>';
  }

  App.$('#search').addEventListener('input', debounce(function () { load().catch(App.fail); }, 300));
  App.$('#status').addEventListener('change', function () { load().catch(App.fail); });
  load().catch(App.fail);

  App.$('#add-invoice').addEventListener('click', async function () {
    try {
      if (!profiles.length) profiles = (await App.api('/api/hotspot/profiles')).data.filter(function (p) { return p.price !== null; });
      invForm.reset();
      invForm.elements.profile_name.innerHTML = '<option value="">بدون باقة</option>' + profiles.map(function (p) { return '<option value="' + App.esc(p.name) + '">' + App.esc(p.name) + '</option>'; }).join('');
      App.modal('invoiceModal').show();
    } catch (e) { App.fail(e); }
  });
  invForm.elements.profile_name.addEventListener('change', function () {
    var p = profiles.find(function (x) { return x.name === invForm.elements.profile_name.value; });
    if (p) invForm.elements.price.value = p.price;
  });
  invForm.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    try {
      var r = await App.busy(invForm.querySelector('[type=submit]'), function () { return App.api('/api/billing/invoices', { method: 'POST', body: App.formData(invForm) }); });
      App.modal('invoiceModal').hide(); App.ok('تم إنشاء الفاتورة ' + r.data.number); await load();
    } catch (e) { App.fail(e); }
  });

  body.addEventListener('click', async function (ev) {
    var b = ev.target.closest('button[data-action]');
    if (!b) return;
    current = rows.find(function (i) { return String(i.id) === b.dataset.id; });
    if (!current) return;
    try {
      if (b.dataset.action === 'pay') {
        payForm.reset();
        App.$('#pay-number').textContent = current.number;
        App.$('#pay-remaining').textContent = App.fmtMoney(current.remaining);
        payForm.elements.amount.value = current.remaining;
        payForm.dataset.ref = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());
        App.modal('payModal').show();
      } else if (b.dataset.action === 'void' && await App.confirm('إلغاء الفاتورة ' + current.number + '؟', 'إلغاء الفاتورة')) {
        await App.api('/api/billing/invoices/' + current.id + '/void', { method: 'POST' });
        App.ok('تم إلغاء الفاتورة'); await load();
      }
    } catch (e) { App.fail(e); }
  });

  payForm.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var d = App.formData(payForm);
    d.invoice_id = current.id; d.client_ref = payForm.dataset.ref;
    try {
      await App.busy(payForm.querySelector('[type=submit]'), function () { return App.api('/api/billing/payments', { method: 'POST', body: d }); });
      App.modal('payModal').hide(); App.ok('تم تسجيل الدفعة'); await load();
    } catch (e) { App.fail(e); }
  });
})();
