// Keyboard navigation for the TracBrowser directory listing

(function() {
  var SELECTED_FILE_ELEM = null;
  var LAST_HOVERED_FILE_ELEM = null;
  var ENABLE_KEY_NAV = true;

  function isHidden(el) {
    return window.getComputedStyle(el).display === 'none';
  }

  // Next/previous element sibling, skipping hidden rows.
  function findSibling(el, direction) {
    do {
      el = direction > 0 ? el.nextElementSibling : el.previousElementSibling;
    } while (el && isHidden(el));
    return el;
  }

  function pickFirst() {
    return document.getElementById('f0') ||
           document.querySelector('#dirlist tr');
  }

  function attr(el, name) {
    return el ? el.getAttribute(name) : null;
  }

  // Remove the sub-entries previously loaded for a folder row
  // ("reload" key), keeping the folder row itself.
  function removeLoadedSubtree(row) {
    row.classList.remove('collapsed');
    var siblings = Array.prototype.slice.call(row.parentNode.children);
    siblings.forEach(function(sib) {
      if (sib !== row && sib.classList.contains(row.id))
        sib.parentNode.removeChild(sib);
    });
  }

  document.addEventListener('keydown', function(event) {
    if (!ENABLE_KEY_NAV)
      return true;
    if (event.ctrlKey)
      return true; // let CTRL+R do its job

    var selection = SELECTED_FILE_ELEM;

    function pickCurrent() {
      selection = LAST_HOVERED_FILE_ELEM;
      if (selection == null)
        selection = pickFirst();
    }

    // Handled: prevent the default action (like returning false in jQuery).
    function done() {
      event.preventDefault();
      event.stopPropagation();
      return false;
    }

    switch (event.which) {
      case 74: // 'j' - next line
        if (selection == null)
          selection = pickFirst();
        else
          selection = findSibling(selection, 1);
        break;
      case 75: // 'k' - previous line
        if (selection == null)
          selection = pickFirst();
        else
          selection = findSibling(selection, -1);
        break;
      case 13: // <Enter>
      case 65: // 'A'nnotate
      case 79: // 'o'pen
      case 82: // 'r'eload
      case 86: // 'v'iew
        if (selection == null)
          pickCurrent();
        if (!selection)
          return done();

        var expander = selection.querySelector('.expander');
        if (expander) {
          if (event.keyCode == 82) { // 'r'eload
            expander.classList.remove('expanded');
            removeLoadedSubtree(selection);
          }
          expander.click();
        } else {
          var href = attr(selection.querySelector('a.file'), 'href');
          if (!href)
            href = attr(selection.querySelector('a.parent'), 'href');
          if (href) {
            if (event.keyCode == 65) // 'a'nnotate also ok for now
              href += (href.indexOf("?") > -1 ? '&' : '?') + 'annotate=blame';
            window.location = href;
          }
        }
        return done();
      case 76: // 'L'og
        if (event.shiftKey && selection != null) {
          var logHref = attr(selection.querySelector('td.rev a'), 'href');
          if (logHref)
            window.location = logHref;
        }
        break;
      default:
        return true;
    }
    if (selection) {
      if (SELECTED_FILE_ELEM != null)
        SELECTED_FILE_ELEM.classList.remove('focus');
      selection.classList.add('focus');
      SELECTED_FILE_ELEM = selection;
    }
    return done();
  });

  function ready(fn) {
    if (document.readyState !== 'loading')
      fn();
    else
      document.addEventListener('DOMContentLoaded', fn);
  }

  ready(function() {
    var inputs = document.querySelectorAll('a,input,select,textarea,button');
    Array.prototype.forEach.call(inputs, function(el) {
      el.addEventListener('focus', function() { ENABLE_KEY_NAV = false; });
      el.addEventListener('blur', function() { ENABLE_KEY_NAV = true; });
    });
    // Remember the directory row under the mouse pointer
    document.addEventListener('mouseover', function(event) {
      var row = event.target.closest ? event.target.closest('#dirlist tr') : null;
      if (row)
        LAST_HOVERED_FILE_ELEM = row;
    });
  });
})();
