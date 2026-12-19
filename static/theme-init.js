(function () {
  try {
    var t = localStorage.getItem('docq.theme.v1');
    if (t === '"light"' || t === '"dark"') t = t.slice(1, -1);
    if (t !== 'light' && t !== 'dark') {
      t = (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
    }
    document.documentElement.setAttribute('data-theme', t);
  } catch (e) {}
})();
