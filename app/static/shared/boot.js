/* Loaded in <head> before the page draws, so a collapsed sidebar doesn't jump open first. */
if (localStorage.getItem('railCollapsed') === '1') document.documentElement.classList.add('rail-collapsed');
