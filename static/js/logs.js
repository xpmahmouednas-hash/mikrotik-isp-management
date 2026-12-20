(function () {
  'use strict';
  var entries = [];
  var SEV = { critical: ['danger', 'حرج'], error: ['danger', 'خطأ'], warning: ['warning', 'تحذير'], info: ['info', 'معلومات'] };
  var CAT = { login: 'تسجيل دخول', connection: 'اتصال', security: 'أمني', general: 'عام' };
  var body = App.$('#log-body');

  function render() {
    var sev = App.$('#severity').value, cat = App.$('#category').value;
    var list = entries.filter(function (e) { return (!sev || e.severity === sev) && (!cat || e.category === cat); });
    body.innerHTML = list.length ? list.map(function (e) {
      var s = SEV[e.severity] || SEV.info;
      var rowCls = e.severity === 'critical' || e.severity === 'error' ? 'table-danger' : (e.severity === 'warning' ? 'table-warning' : '');
      return '<tr class="' + rowCls + '"><td class="mono">' + App.esc(e.date || '—') + '</td><td class="mono">' + App.esc(e.time) + '</td><td>' + App.esc(CAT[e.category] || e.category) +
        '</td><td class="wrap mono">' + App.esc(e.message) + '</td><td><span class="badge text-bg-' + s[0] + '">' + s[1] + '</span></td></tr>';
    }).join('') : '<tr><td colspan="5" class="text-center text-body-secondary py-4">لا توجد سجلات مطابقة</td></tr>';
  }

  async function load() {
    var r = await App.api('/api/logs?limit=' + App.$('#limit').value);
    entries = r.data; App.setRouter(true);
    App.$('#severity-counts').innerHTML = Object.keys(r.meta.counts).map(function (k) {
      var s = SEV[k] || SEV.info; return '<span class="badge text-bg-' + s[0] + ' me-1">' + s[1] + ': ' + App.fmtNum(r.meta.counts[k]) + '</span>';
    }).join('');
    render();
  }

  App.autoRefresh(load, 30000);
  ['severity', 'category'].forEach(function (id) { App.$('#' + id).addEventListener('change', render); });
  App.$('#limit').addEventListener('change', function () { load().catch(App.fail); });

  var tab = App.$('#activity-tab');
  if (tab) tab.addEventListener('shown.bs.tab', async function () {
    try {
      var r = await App.api('/api/activity?limit=200');
      App.$('#activity-body').innerHTML = r.data.map(function (a) {
        return '<tr><td>' + App.esc(App.fmtDate(a.created_at)) + '</td><td>' + App.esc(a.admin_username) + '</td><td class="mono">' + App.esc(a.action) + '</td><td>' + App.esc(a.target) +
          '</td><td class="wrap">' + App.esc(a.details) + '</td><td class="mono">' + App.esc(a.ip) + '</td></tr>';
      }).join('') || '<tr><td colspan="6" class="text-center text-body-secondary py-3">لا توجد عمليات</td></tr>';
    } catch (e) { App.fail(e); }
  });
})();
