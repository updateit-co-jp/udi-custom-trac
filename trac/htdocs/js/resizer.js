// Allow resizing <textarea> elements through a drag bar

(function() {
  function ready(fn) {
    if (document.readyState !== 'loading')
      fn();
    else
      document.addEventListener('DOMContentLoaded', fn);
  }

  ready(function() {
    var textareas = document.querySelectorAll('textarea.trac-resizable');
    Array.prototype.forEach.call(textareas, function(textarea) {
      var heightOffset;
      var minHeight;

      function dragging(e) {
        var height = Math.max(minHeight, heightOffset + e.pageY);
        textarea.style.height = height + 'px';
        e.preventDefault();
        e.stopPropagation();
      }

      function endDrag() {
        textarea.focus();
        document.removeEventListener('mousemove', dragging);
        document.removeEventListener('mouseup', endDrag);
      }

      function beginDrag(e) {
        var style = window.getComputedStyle(textarea);
        heightOffset = parseFloat(style.height) - e.pageY;
        minHeight = 32;
        // Keep a minimum content height of 32px in either box model.
        if (style.boxSizing === 'border-box')
          minHeight += parseFloat(style.paddingTop) +
                       parseFloat(style.paddingBottom) +
                       parseFloat(style.borderTopWidth) +
                       parseFloat(style.borderBottomWidth);
        textarea.blur();
        document.addEventListener('mousemove', dragging);
        document.addEventListener('mouseup', endDrag);
        e.preventDefault();
        e.stopPropagation();
      }

      var grip = document.createElement('div');
      grip.className = 'trac-grip';
      grip.addEventListener('mousedown', beginDrag);

      var wrapper = document.createElement('div');
      wrapper.className = 'trac-resizable';
      var inner = document.createElement('div');
      wrapper.appendChild(inner);
      textarea.parentNode.insertBefore(wrapper, textarea);
      inner.appendChild(textarea);
      inner.appendChild(grip);

      grip.style.marginLeft = (textarea.offsetLeft - grip.offsetLeft) + 'px';
      grip.style.marginRight = (grip.offsetWidth - textarea.offsetWidth) + 'px';
    });
  });
})();
