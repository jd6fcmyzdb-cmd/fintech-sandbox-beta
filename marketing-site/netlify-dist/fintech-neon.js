/* Tooplate Neon Carbon interactions with product-specific labels and accessible menu state. */
(function () {
  'use strict';
  var mainStage = document.getElementById('mainStage');
  var hamburger = document.querySelector('.hamburger');
  var mobileNav = document.querySelector('.mobile-nav');
  var mobileLinks = document.querySelectorAll('.mobile-nav a');
  var sidebarIcons = document.querySelectorAll('.sidebar-icon');
  var revealEls = document.querySelectorAll('.reveal');

  if ('IntersectionObserver' in window) {
    var revealObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add('visible');
          revealObserver.unobserve(entry.target);
        }
      });
    }, { root: window.matchMedia('(max-width: 768px)').matches ? null : mainStage, threshold: 0.08 });
    revealEls.forEach(function (element) { revealObserver.observe(element); });
  } else {
    revealEls.forEach(function (element) { element.classList.add('visible'); });
  }

  var sectionIds = ['hero', 'cards', 'feed', 'media', 'vault', 'console'];
  var sections = sectionIds.map(function (id) { return document.getElementById(id); }).filter(Boolean);
  if ('IntersectionObserver' in window) {
    var sectionObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          var activeHref = '#' + entry.target.id;
          sidebarIcons.forEach(function (icon) { icon.classList.toggle('active', icon.getAttribute('href') === activeHref); });
        }
      });
    }, { root: window.matchMedia('(max-width: 768px)').matches ? null : mainStage, threshold: 0.25 });
    sections.forEach(function (section) { sectionObserver.observe(section); });
  }

  function closeMenu() {
    hamburger.classList.remove('open');
    mobileNav.classList.remove('open');
    hamburger.setAttribute('aria-expanded', 'false');
    hamburger.setAttribute('aria-label', '메뉴 열기');
    document.body.style.overflow = '';
  }
  hamburger.addEventListener('click', function () {
    var isOpen = hamburger.classList.toggle('open');
    mobileNav.classList.toggle('open', isOpen);
    hamburger.setAttribute('aria-expanded', String(isOpen));
    hamburger.setAttribute('aria-label', isOpen ? '메뉴 닫기' : '메뉴 열기');
    document.body.style.overflow = isOpen ? 'hidden' : '';
  });
  mobileLinks.forEach(function (link) { link.addEventListener('click', closeMenu); });
  sidebarIcons.forEach(function (icon) {
    icon.addEventListener('click', function (event) {
      var target = document.querySelector(icon.getAttribute('href'));
      if (target) { event.preventDefault(); target.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
    });
  });
})();
