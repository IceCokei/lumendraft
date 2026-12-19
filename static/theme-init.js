(function () {
  function norm(v) {
    if (v === '"light"' || v === '"dark"') v = v.slice(1, -1);
    return (v === 'light' || v === 'dark') ? v : null;
  }
  var t = null;
  try { t = norm(localStorage.getItem('docq.theme.v1')); } catch (e) {}
  if (!t) {
    try {
      var m = document.cookie.match(/(?:^|;\s*)ld_theme=(light|dark)(?:;|$)/);
      if (m) t = m[1];
    } catch (e) {}
  }
  if (!t) {
    t = (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
  }
  document.documentElement.setAttribute('data-theme', t);
})();
