/* Dark mode: restored before first paint (script is in <head>), toggled from the navbar. */
(function () {
    'use strict';
    let dark = false;
    try { dark = localStorage.getItem('theme') === 'dark'; } catch (err) { /* storage disabled */ }
    if (dark) document.documentElement.classList.replace('light', 'dark');

    window.toggleDarkMode = function () {
        const root = document.documentElement;
        const nowDark = !root.classList.contains('dark');
        root.classList.toggle('dark', nowDark);
        root.classList.toggle('light', !nowDark);
        try { localStorage.setItem('theme', nowDark ? 'dark' : 'light'); } catch (err) { /* ignore */ }
    };
})();
