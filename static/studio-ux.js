/* Unified Jinja Studio navigation and accessible request feedback. */
(function () {
  function init() {
    // One shared navigation interaction across Cleaner, Analyst, Architect and reports.
    const toggle = document.getElementById('studioNavToggle');
    const overlay = document.getElementById('studioMobileOverlay');
    const sidebar = document.getElementById('studioSideNav');
    if (toggle && overlay && sidebar) {
      const setOpen = (open, restoreFocus = false) => {
        document.body.classList.toggle('nav-open', open);
        toggle.setAttribute('aria-expanded', String(open));
        toggle.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
        overlay.hidden = !open;
        if (open) sidebar.querySelector('a.nav-item')?.focus();
        else if (restoreFocus) toggle.focus();
      };
      toggle.addEventListener('click', () => setOpen(!document.body.classList.contains('nav-open')));
      overlay.addEventListener('click', () => setOpen(false, true));
      sidebar.addEventListener('click', (event) => {
        if (event.target.closest('a.nav-item')) setOpen(false);
      });
      document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && document.body.classList.contains('nav-open')) {
          setOpen(false, true);
        }
      });
      window.addEventListener('resize', () => {
        if (window.innerWidth >= 1024 && document.body.classList.contains('nav-open')) setOpen(false);
      });
    }

    const workspaceActions = ['/clean', '/analyze', '/design', '/run-full-system'];
    document.querySelectorAll('form').forEach((form) => {
      const action = new URL(form.getAttribute('action') || location.pathname, location.href).pathname;
      if ((form.method || 'get').toLowerCase() !== 'post' || !workspaceActions.includes(action)) return;
      let submitting = false;
      form.addEventListener('submit', (event) => {
        if (submitting) { event.preventDefault(); return; }
        submitting = true;
        const status = document.createElement('p');
        status.className = 'studio-processing';
        status.setAttribute('role', 'status');
        status.setAttribute('aria-live', 'polite');
        status.textContent = 'Processing your request. Your original data is preserved.';
        form.appendChild(status);
        form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach((button) => {
          button.disabled = true;
          if (button.tagName === 'BUTTON') button.textContent = 'Processing…';
        });
      });
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
