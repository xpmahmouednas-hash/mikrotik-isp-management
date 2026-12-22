(function () {
  'use strict';
  var charts = {}, loadSeries = { labels: [], cpu: [], mem: [] };
  var SRC = { router: 'المصدر: اتصال مباشر', snapshot: 'المصدر: لقطة مزامنة', database: 'المصدر: قاعدة البيانات' };

  function setStat(key, text, source) {
    App.$('#stat-' + key).textContent = text;
    var s = App.$('#src-' + key);
    if (s) s.textContent = source ? (SRC[source] || '') : '';
  }

  function makeChart(id, config) {
    if (typeof Chart === 'undefined') return null;       // Chart.js CDN unreachable (offline)
    var canvas = App.$(id);
    if (charts[id]) charts[id].destroy();
    charts[id] = new Chart(canvas, config);
    return charts[id];
  }

  function render(d) {
    var r = d.router, s = d.stats, src = d.sources;
    var sourceBadge = App.$('#data-source-badge');
    if (sourceBadge) {
      var isSnapshot = d.data_source === 'snapshot';
      sourceBadge.className = 'badge text-bg-' + (isSnapshot ? 'info' : 'success');
      sourceBadge.textContent = isSnapshot ? 'لقطة مزامنة' : 'اتصال مباشر';
      App.$('#snapshot-time').textContent = d.last_synced_at ? 'آخر مزامنة: ' + App.fmtDate(d.last_synced_at) + ' UTC' : '';
    }
    var alertBox = App.$('#router-alert');
    if (!r.configured) {
      alertBox.innerHTML = 'لم يتم ضبط الراوتر بعد. افتح <a href="/settings">الإعدادات</a> وأدخل بيانات الاتصال.';
      alertBox.classList.remove('d-none');
    } else if (!r.connected && d.data_source !== 'snapshot') {
      alertBox.textContent = 'تعذر الاتصال بالراوتر: ' + (r.error || '') + ' — الأرقام المأخوذة من الراوتر غير متاحة الآن.';
      alertBox.classList.remove('d-none');
    } else alertBox.classList.add('d-none');

    App.setRouter(r.connected, r.connected ? 'متصل' : (r.configured ? 'غير متصل' : 'غير مضبوط'));
    var dash = '—';
    var has = function (k) { return s[k] !== undefined && s[k] !== null; };
    setStat('users_total', has('users_total') ? App.fmtNum(s.users_total) : dash, has('users_total') && src.users_total);
    setStat('users_online', has('users_online') ? App.fmtNum(s.users_online) : dash, has('users_online') && src.users_online);
    setStat('users_offline', has('users_offline') ? App.fmtNum(s.users_offline) : dash, has('users_offline') && src.users_offline);
    setStat('expired_accounts', App.fmtNum(s.expired_accounts), src.expired_accounts);
    setStat('profiles_count', has('profiles_count') ? App.fmtNum(s.profiles_count) : dash, has('profiles_count') && src.profiles_count);
    setStat('revenue', App.fmtMoney(s.revenue, s.currency), 'database');
    setStat('total_bytes', has('total_bytes') ? App.fmtBytes(s.total_bytes) : dash, has('total_bytes') && src.total_bytes);
    var stateEl = App.$('#stat-router_state');
    stateEl.textContent = r.connected ? 'متصل' : (r.configured ? 'غير متصل' : 'غير مضبوط');
    stateEl.className = 'stat-value text-' + (r.connected ? 'success' : 'danger');
    App.$('#src-router_state').textContent = r.connected && r.latency_ms != null ? 'زمن الاستجابة: ' + App.fmtNum(r.latency_ms) + ' م.ث' : '';

    App.$('#r-identity').textContent = r.identity || dash;
    App.$('#r-version').textContent = r.version || dash;
    App.$('#r-board').textContent = r.board || dash;
    App.$('#r-uptime').textContent = r.uptime || dash;
    App.$('#r-latency').textContent = r.latency_ms != null ? App.fmtNum(r.latency_ms) + ' م.ث' : dash;

    if (has('cpu_load')) {
      App.$('#r-cpu-text').textContent = App.fmtNum(s.cpu_load) + '%';
      var cb = App.$('#r-cpu-bar');
      cb.style.width = s.cpu_load + '%';
      cb.className = 'progress-bar ' + (s.cpu_load >= 90 ? 'bg-danger' : s.cpu_load >= 70 ? 'bg-warning' : 'bg-success');
      var usedPct = s.total_memory ? Math.round((s.total_memory - s.free_memory) * 100 / s.total_memory) : 0;
      App.$('#r-mem-text').textContent = App.fmtNum(usedPct) + '% (' + App.fmtBytes(s.total_memory - s.free_memory) + ' من ' + App.fmtBytes(s.total_memory) + ')';
      App.$('#r-mem-bar').style.width = usedPct + '%';
      loadSeries.labels.push(new Date().toLocaleTimeString('ar-EG'));
      loadSeries.cpu.push(s.cpu_load); loadSeries.mem.push(usedPct);
      ['labels', 'cpu', 'mem'].forEach(function (k) { if (loadSeries[k].length > 40) loadSeries[k].shift(); });
    }

    var expired = s.expired_accounts || 0;
    makeChart('#chart-users', {
      type: 'doughnut',
      data: { labels: ['متصل', 'غير متصل', 'منتهي'], datasets: [{ data: [s.users_online || 0, Math.max((s.users_offline || 0) - 0, 0), expired], backgroundColor: ['#198754', '#6c757d', '#dc3545'] }] },
      options: { maintainAspectRatio: false, plugins: { legend: { position: 'bottom' } } },
    });
    makeChart('#chart-revenue', {
      type: 'bar',
      data: { labels: s.revenue_week.map(function (x) { return App.fmtDay(x.date); }), datasets: [{ label: 'الإيرادات', data: s.revenue_week.map(function (x) { return x.total; }), backgroundColor: '#0d6efd' }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true } } },
    });
    makeChart('#chart-load', {
      type: 'line',
      data: { labels: loadSeries.labels.slice(), datasets: [
        { label: 'المعالج %', data: loadSeries.cpu.slice(), borderColor: '#dc3545', tension: .3 },
        { label: 'الذاكرة %', data: loadSeries.mem.slice(), borderColor: '#0dcaf0', tension: .3 }] },
      options: { maintainAspectRatio: false, animation: false, scales: { y: { min: 0, max: 100 } }, plugins: { legend: { position: 'bottom' } } },
    });
  }

  async function renderServer() {
    var badge = App.$('#server-state');
    try {
      var r = await App.api('/api/server/status'), d = r.data;
      badge.className = 'badge text-bg-success'; badge.textContent = 'يعمل';
      App.$('#srv-host').textContent = d.hostname || '—';
      App.$('#srv-os').textContent = d.os || '—';
      App.$('#srv-python').textContent = d.python || '—';
      App.$('#srv-arch').textContent = d.architecture || '—';
      App.$('#srv-load').textContent = d.cpu_load_1m == null ? 'غير متاح' : d.cpu_load_1m;
      var uptime = Math.max(0, d.process_uptime_seconds || 0);
      App.$('#srv-uptime').textContent = Math.floor(uptime / 86400) + ' يوم ' + Math.floor((uptime % 86400) / 3600) + ' ساعة';
      var memPct = d.memory_total ? Math.round((d.memory_total - d.memory_available) * 100 / d.memory_total) : null;
      App.$('#srv-memory').textContent = memPct == null ? 'غير متاح' : App.fmtBytes(d.memory_available) + ' متاح من ' + App.fmtBytes(d.memory_total);
      App.$('#srv-memory-bar').style.width = (memPct == null ? 0 : memPct) + '%';
      var diskPct = d.disk_total ? Math.round((d.disk_total - d.disk_free) * 100 / d.disk_total) : 0;
      App.$('#srv-disk').textContent = App.fmtBytes(d.disk_free) + ' متاح من ' + App.fmtBytes(d.disk_total);
      App.$('#srv-disk-bar').style.width = diskPct + '%';
    } catch (e) { badge.className = 'badge text-bg-danger'; badge.textContent = 'تعذر قراءة الحالة'; }
  }

  var ctl = App.autoRefresh(async function () {
    var d = await App.api('/api/status');
    render(d);
    await renderServer();
  }, 30000);
  App.$('#refresh-now').addEventListener('click', function () { ctl.refresh(); });
})();
