(function () {
  'use strict';
  var btn = App.$('#analyze'), alertBox = App.$('#ai-alert');

  function show(r) {
    App.$('#ai-result-card').classList.remove('d-none');
    App.$('#ai-report').textContent = r.report;          // plain text: model output is never injected as HTML
    App.$('#ai-meta').textContent = (r.model || '') + ' · ' + App.fmtDate(r.created_at);
  }

  async function history() {
    try {
      var r = await App.api('/api/ai/reports');
      if (!r.data.length) return;
      var list = App.$('#ai-history');
      list.innerHTML = '';
      r.data.forEach(function (x) {
        var item = document.createElement('button');
        item.type = 'button'; item.className = 'list-group-item list-group-item-action';
        item.textContent = App.fmtDate(x.created_at) + ' — ' + x.model + (x.created_by ? ' — ' + x.created_by : '');
        item.addEventListener('click', function () { show({ report: x.report_text, model: x.model, created_at: x.created_at }); window.scrollTo({ top: 0, behavior: 'smooth' }); });
        list.appendChild(item);
      });
    } catch (e) { /* history is optional */ }
  }

  if (btn) btn.addEventListener('click', async function () {
    alertBox.classList.add('d-none');
    var original = btn.innerHTML;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> جارٍ التحليل…';
    try {
      var r = await App.busy(btn, function () { return App.api('/api/ai/analyze'); });
      show(r.data); history();
    } catch (e) { alertBox.textContent = e.message; alertBox.classList.remove('d-none'); }
    finally { btn.innerHTML = original; }
  });
  history();
})();
