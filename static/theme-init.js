(function () {
  function norm(v) {
    if (typeof v !== 'string') return null;
    if (v === '"auto"' || v === '"light"' || v === '"dark"') v = v.slice(1, -1);
    return (v === 'auto' || v === 'light' || v === 'dark') ? v : null;
  }
  var mode = null;
  try { mode = norm(localStorage.getItem('docq.theme.v1')); } catch (e) {}
  if (!mode) {
    try {
      var m = document.cookie.match(/(?:^|;\s*)ld_theme=(auto|light|dark)(?:;|$)/);
      if (m) mode = m[1];
    } catch (e) {}
  }
  if (!mode) mode = 'auto';
  var effective = (mode === 'light' || mode === 'dark')
    ? mode
    : ((window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark');
  document.documentElement.setAttribute('data-theme', effective);
})();
