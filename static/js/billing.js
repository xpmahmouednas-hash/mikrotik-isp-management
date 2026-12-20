(function () {
  'use strict';
  var METHOD = { cash: 'نقداً', transfer: 'تحويل', card: 'بطاقة', other: 'أخرى' };
  var KIND = { new: 'جديد', renewal: 'تجديد' };
  var charts = {};
  var payForm = App.$('#payment-form');

  function debounce(fn, ms) { var t; return function () { clearTimeout(t); t = setTimeout(fn, ms); }; }

  async function loadPayments() {
    var q = encodeURIComponent(App.$('#pay-search').value.trim());
    var r = await App.api('/api/billing/payments?q=' + q);
    App.$('#pay-body').innerHTML = r.data.length ? r.data.map(function (p) {
      return '<tr><td>' + p.id + '</td><td>' + App.esc(App.fmtDate(p.paid_at)) + '</td><td>' + App.esc(p.username) + '</td><td class="mono">' + App.esc(p.invoice_number || '—') +
        '</td><td class="fw-semibold">' + App.fmtMoney(p.amount) + '</td><td>' + App.esc(METHOD[p.method] || p.method) + '</td><td class="wrap">' + App.esc(p.notes) + '</td><td>' + App.esc(p.created_by) + '</td></tr>';
    }).join('') : '<tr><td colspan="8" class="text-center text-body-secondary py-4">لا توجد مدفوعات</td></tr>';
  }

  async function loadSubs() {
    var q = encodeURIComponent(App.$('#subs-search').value.trim());
    var r = await App.api('/api/billing/subscriptions?q=' + q + '&status=' + App.$('#subs-status').value);
    App.$('#subs-body').innerHTML = r.data.length ? r.data.map(function (s) {
      var st = s.status === 'active' && s.near_expiry ? 'near_expiry' : s.status;
      return '<tr><td class="fw-semibold">' + App.esc(s.username) + '</td><td>' + App.esc(s.customer_name || '—') + '</td><td>' + App.esc(s.profile_name) + '</td><td>' + App.esc(KIND[s.kind] || s.kind) +
        '</td><td>' + App.esc(App.fmtDate(s.start_date)) + '</td><td>' + App.esc(App.fmtDate(s.end_date)) + '</td><td>' + App.fmtMoney(s.price) + '</td><td>' + App.badge(st) + '</td></tr>';
    }).join('') : '<tr><td colspan="8" class="text-center text-body-secondary py-4">لا توجد اشتراكات</td></tr>';
  }

  function chart(id, labels, data, color) {
    if (typeof Chart === 'undefined') return;
    if (charts[id]) charts[id].destroy();
    charts[id] = new Chart(App.$(id), { type: 'bar', data: { labels: labels, datasets: [{ label: 'الإيرادات', data: data, backgroundColor: color }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true } } } });
  }

  async function loadReports() {
    var r = (await App.api('/api/billing/reports')).data;
    var c = r.counts, cur = r.currency;
    var cards = [['إجمالي المحصّل', App.fmtMoney(r.collected_total, cur), 'success'], ['مبالغ غير محصّلة', App.fmtMoney(r.unpaid_total, cur) + ' (' + App.fmtNum(r.unpaid_count) + ' فاتورة)', 'danger'],
      ['اشتراكات جديدة هذا الشهر', App.fmtNum(c.new_month), 'primary'], ['اشتراكات مجددة هذا الشهر', App.fmtNum(c.renewed_month), 'info'],
      ['اشتراكات منتهية', App.fmtNum(c.expired_total), 'secondary'], ['اشتراكات سارية', App.fmtNum(c.active_total), 'success']];
    App.$('#report-cards').innerHTML = cards.map(function (x) {
      return '<div class="col-6 col-lg-4"><div class="card h-100"><div class="card-body"><div class="small text-body-secondary">' + x[0] + '</div><div class="fs-5 fw-bold text-' + x[2] + '">' + App.esc(x[1]) + '</div></div></div></div>';
    }).join('');
    chart('#chart-daily', r.daily.map(function (x) { return App.fmtDay(x.period); }), r.daily.map(function (x) { return x.total; }), '#0d6efd');
    chart('#chart-monthly', r.monthly.map(function (x) { return x.period; }), r.monthly.map(function (x) { return x.total; }), '#198754');
    App.$('#yearly-body').innerHTML = r.yearly.length ? r.yearly.map(function (x) {
      return '<tr><td>' + App.esc(x.period) + '</td><td>' + App.fmtNum(x.count) + '</td><td>' + App.fmtMoney(x.total, cur) + '</td></tr>';
    }).join('') : '<tr><td colspan="3" class="text-center text-body-secondary">لا توجد بيانات</td></tr>';
  }

  var loaded = { subs: false, reports: false };
  App.$$('#billing-tabs button').forEach(function (b) {
    b.addEventListener('shown.bs.tab', function () {
      var t = b.dataset.bsTarget;
      if (t === '#tab-subs') loadSubs().catch(App.fail);
      if (t === '#tab-reports') loadReports().catch(App.fail);
    });
  });
  if (new URLSearchParams(location.search).get('tab') === 'subscriptions') bootstrap.Tab.getOrCreateInstance(App.$('#subs-tab-btn')).show();

  App.$('#pay-search').addEventListener('input', debounce(function () { loadPayments().catch(App.fail); }, 300));
  App.$('#subs-search').addEventListener('input', debounce(function () { loadSubs().catch(App.fail); }, 300));
  App.$('#subs-status').addEventListener('change', function () { loadSubs().catch(App.fail); });
  loadPayments().catch(App.fail);

  /* new payment */
  App.$('#add-payment').addEventListener('click', async function () {
    payForm.reset();
    try {
      var inv = (await App.api('/api/billing/invoices?limit=200')).data.filter(function (i) { return i.status === 'unpaid' || i.status === 'partial'; });
      payForm.elements.invoice_id.innerHTML = '<option value="">دفعة بدون فاتورة</option>' + inv.map(function (i) {
        return '<option value="' + i.id + '">' + App.esc(i.number + ' — ' + i.username + ' — المتبقي ' + i.remaining) + '</option>';
      }).join('');
      App.$('#pay-user-box').classList.remove('d-none');
      payForm.dataset.ref = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());
      App.modal('paymentModal').show();
    } catch (e) { App.fail(e); }
  });
  payForm.elements.invoice_id.addEventListener('change', function () { App.$('#pay-user-box').classList.toggle('d-none', !!this.value); });
  payForm.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var d = App.formData(payForm);
    d.client_ref = payForm.dataset.ref;      // idempotency key: a double click cannot record two payments
    try {
      await App.busy(payForm.querySelector('[type=submit]'), function () { return App.api('/api/billing/payments', { method: 'POST', body: d }); });
      App.modal('paymentModal').hide(); App.ok('تم تسجيل الدفعة'); await loadPayments();
    } catch (e) { App.fail(e); }
  });

  App.$('#sync-now').addEventListener('click', async function () {
    try {
      var r = (await App.api('/api/billing/sync', { method: 'POST' })).data;
      App.ok('انتهى ' + r.expired + ' اشتراك، وعُطّل ' + r.disabled + ' حساب على الراوتر' + (r.router_error ? ' (تعذر الوصول للراوتر، ستُعاد المحاولة لاحقاً)' : ''));
      loadSubs().catch(function () {});
    } catch (e) { App.fail(e); }
  });
})();
