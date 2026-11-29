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
      var offset = null;

      function dragging(e) {
        textarea.style.height = Math.max(32, offset + e.pageY) + 'px';
        e.preventDefault();
      }

      function endDrag() {
        textarea.focus();
        document.removeEventListener('mousemove', dragging);
        document.removeEventListener('mouseup', endDrag);
      }

      function beginDrag(e) {
        offset = textarea.offsetHeight - e.pageY;
        textarea.blur();
        document.addEventListener('mousemove', dragging);
        document.addEventListener('mouseup', endDrag);
        e.preventDefault();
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
