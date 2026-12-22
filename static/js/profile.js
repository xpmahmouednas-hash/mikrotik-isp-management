(function () {
  'use strict';
  var avatar = App.$('#profile-avatar'), fallback = App.$('#profile-avatar-fallback');
  function showAvatar(url) {
    if (url) { avatar.src = url + '?v=' + Date.now(); avatar.classList.remove('d-none'); fallback.classList.add('d-none'); }
    else { avatar.removeAttribute('src'); avatar.classList.add('d-none'); fallback.classList.remove('d-none'); }
  }
  App.api('/api/account/profile').then(function (r) { showAvatar(r.data.avatar_url); }).catch(App.fail);
  App.$('#avatar-form').addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var file = App.$('#avatar-file').files[0];
    if (!file) return App.fail('اختر صورة أولاً');
    if (file.size > 3 * 1024 * 1024) return App.fail('حجم الصورة أكبر من 3 ميجابايت');
    var data = new FormData(); data.append('avatar', file);
    try { var r = await App.api('/api/account/profile/avatar', { method: 'POST', body: data }); showAvatar(r.data.avatar_url); ev.target.reset(); App.ok('تم تحديث الصورة الشخصية'); }
    catch (e) { App.fail(e); }
  });
  App.$('#avatar-delete').addEventListener('click', async function () {
    if (!(await App.confirm('حذف الصورة الشخصية الحالية؟', 'حذف الصورة'))) return;
    try { await App.api('/api/account/profile/avatar', { method: 'DELETE' }); showAvatar(''); App.ok('تم حذف الصورة'); }
    catch (e) { App.fail(e); }
  });
  App.$('#profile-password-form').addEventListener('submit', async function (ev) {
    ev.preventDefault();
    try { await App.api('/api/account/password', { method: 'POST', body: App.formData(ev.target) }); ev.target.reset(); App.ok('تم تغيير كلمة المرور بنجاح'); }
    catch (e) { App.fail(e); }
  });
})();
