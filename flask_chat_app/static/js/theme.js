// ============================
// Theme (Dark Mode) Management
// ============================

// Restore theme before paint — this runs immediately in <head>
(function () {
    var isDark = localStorage.getItem('theme') === 'dark';
    if (isDark) document.documentElement.classList.replace('light', 'dark');
    document.addEventListener('DOMContentLoaded', function () {
        var toggle = document.getElementById('themeToggle');
        if (toggle && isDark) toggle.classList.add('dark');
    });
})();
