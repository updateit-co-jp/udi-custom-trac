/* Drag-and-drop file selection for the "Add Attachment" page.
 *
 * Copyright (c) 2006-2026 update it, Inc.
 * All rights reserved.
 *
 * A file dropped anywhere on the page is put into the file input of the
 * attachment form, as if it had been chosen with the file dialog. The form
 * is not submitted automatically. Dropping a file outside the page content
 * never makes the browser open it.
 */
jQuery(function($) {
  var form = document.getElementById('attachment');
  var input = form && form.querySelector('input[type=file][name=attachment]');
  if (!input)
    return;

  var zone = document.getElementById('content') || document.body;
  var dragDepth = 0;
  var hint = $('<p class="attachment-dnd-hint"></p>')
    .text(_("Drop a file here to select it"))
    .hide().prependTo(form);

  function hasFiles(event) {
    var types = event.dataTransfer && event.dataTransfer.types;
    return !!types && Array.prototype.indexOf.call(types, 'Files') !== -1;
  }

  function setActive(active) {
    $(zone).toggleClass('attachment-dnd-active', active);
    hint.toggle(active);
  }

  // Never let the browser open a file that is dropped outside the zone
  $(window).on('dragover drop', function(event) {
    if (hasFiles(event.originalEvent))
      event.preventDefault();
  });

  $(zone).on('dragenter', function(event) {
    if (!hasFiles(event.originalEvent))
      return;
    event.preventDefault();
    dragDepth++;
    setActive(true);
  }).on('dragover', function(event) {
    if (!hasFiles(event.originalEvent))
      return;
    event.preventDefault();
    event.originalEvent.dataTransfer.dropEffect = 'copy';
  }).on('dragleave', function(event) {
    if (!hasFiles(event.originalEvent))
      return;
    dragDepth--;
    if (dragDepth <= 0) {
      dragDepth = 0;
      setActive(false);
    }
  }).on('drop', function(event) {
    if (!hasFiles(event.originalEvent))
      return;
    event.preventDefault();
    dragDepth = 0;
    setActive(false);
    var files = event.originalEvent.dataTransfer.files;
    if (!files || !files.length)
      return;
    // The input accepts a single file: use the first one
    try {
      var transfer = new DataTransfer();
      transfer.items.add(files[0]);
      input.files = transfer.files;
    } catch (e) {
      input.files = files;
    }
    $(input).trigger('change');
  });
});
