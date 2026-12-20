(function () {
  'use strict';
  var rows = [];
  var body = App.$('#active-body');

  function render() {
    var q = App.norm(App.$('#search').value.trim());
    var list = rows.filter(function (r) { return !q || App.norm([r.user, r.address, r.mac_address].join(' ')).indexOf(q) !== -1; });
    if (!list.length) { body.innerHTML = '<tr><td colspan="10" class="text-center text-body-secondary py-4">لا يوجد متصلون حالياً</td></tr>'; return; }
    body.innerHTML = list.map(function (r) {
      var kick = App.can('operator') ? '<button type="button" class="btn btn-sm btn-outline-danger" data-id="' + App.esc(r.id) + '"><i class="bi bi-plug"></i> فصل</button>' : '';
      return '<tr><td class="fw-semibold">' + App.esc(r.user) + '</td><td class="mono">' + App.esc(r.address) + '</td><td class="mono">' + App.esc(r.mac_address) + '</td>' +
        '<td>' + App.esc(r.server) + '</td><td>' + App.esc(App.fmtDate(r.login_time)) + '</td><td>' + App.esc(r.uptime) + '</td>' +
        '<td>' + App.fmtBytes(r.upload) + '</td><td>' + App.fmtBytes(r.download) + '</td><td>' + App.fmtBytes(r.total_bytes) + '</td><td>' + kick + '</td></tr>';
    }).join('');
  }

  async function load(force) {
    var r = await App.api('/api/hotspot/active' + (force ? '?force=1' : ''));
    rows = r.data; App.$('#total-usage').textContent = App.fmtBytes(r.meta.total_bytes);
    App.setRouter(true); render();
  }

  App.autoRefresh(function () { return load(false); }, 30000);
  App.$('#search').addEventListener('input', render);

  body.addEventListener('click', async function (ev) {
    var b = ev.target.closest('button[data-id]');
    if (!b) return;
    var row = rows.find(function (r) { return r.id === b.dataset.id; });
    if (!row || !(await App.confirm('فصل الجلسة الحالية للمستخدم ' + row.user + '؟', 'فصل'))) return;
    try {
      await App.api('/api/hotspot/active/' + encodeURIComponent(row.id), { method: 'DELETE' });   // exact router session id
      App.ok('تم فصل الجلسة'); await load(true);
    } catch (e) { App.fail(e); await load(true).catch(function () {}); }
  });
})();
