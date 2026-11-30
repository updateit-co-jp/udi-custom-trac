/* Drag-and-drop attachment upload for the ticket view.
 *
 * Copyright (c) 2006-2026 update it, Inc.
 * All rights reserved.
 *
 * Files dropped onto the attachment section are uploaded one by one
 * through the regular attachment form endpoint (action=new) using
 * XMLHttpRequest. The server applies the same validation, permission
 * and size checks as for the "Attach file" form; the client-side size
 * check only avoids pointless uploads.
 *
 * Expects the global `attachment_dnd` set by the server:
 *   { href: attachment URL of the ticket, max_size: bytes or -1,
 *     token: form token }
 */
jQuery(function($) {
  var cfg = window.attachment_dnd;
  var target = document.getElementById('attachments');
  if (!cfg || !target || !window.FormData)
    return;

  var queue = [];
  var uploading = false;
  var succeeded = 0;
  var failures = [];
  var dragDepth = 0;
  var noticeTimer;
  var refreshRequest;
  var statusBox = $('<p class="attachment-dnd-status" role="status"></p>')
    .hide().prependTo(target);
  var refreshWarning = $('<p class="attachment-dnd-status error" role="status"></p>')
    .hide().insertAfter(statusBox);
  var dropHint = $('<p class="attachment-dnd-hint"></p>')
    .text(_("Drop files here to attach them"))
    .hide().appendTo(target);

  function hasFiles(event) {
    var types = event.dataTransfer && event.dataTransfer.types;
    return !!types && Array.prototype.indexOf.call(types, 'Files') !== -1;
  }

  function setActive(active) {
    $(target).toggleClass('attachment-dnd-active', active);
    dropHint.toggle(active);
  }

  function showNotice(text, isError) {
    statusBox.toggleClass('error', isError).text(text).show();
  }

  function enqueue(files) {
    clearTimeout(noticeTimer);
    var tooLarge = [];
    $.each(files, function(i, file) {
      if (cfg.max_size >= 0 && file.size > cfg.max_size) {
        tooLarge.push(file.name);
        return;
      }
      if (file.size === 0) {
        failures.push(_("Can't upload empty file") + ': ' + file.name);
        return;
      }
      queue.push(file);
    });
    $.each(tooLarge, function(i, name) {
      failures.push(_("File exceeds the maximum attachment size") +
                    ': ' + name);
    });
    uploadNext();
  }

  function uploadNext() {
    if (uploading)
      return;
    var file = queue.shift();
    if (!file) {
      finish();
      return;
    }
    uploading = true;
    var total = succeeded + failures.length + queue.length + 1;
    var index = succeeded + failures.length + 1;
    var label = _("Uploading %(file)s (%(index)s of %(total)s)", {
      file: file.name, index: index, total: total});
    showNotice(label, false);
    var progress = $('<progress max="100" value="0"></progress>')
      .appendTo(statusBox);

    var form = new FormData();
    form.append('__FORM_TOKEN', cfg.token);
    form.append('action', 'new');
    form.append('attachment_dnd', '1');
    form.append('attachment', file, file.name);

    var xhr = new XMLHttpRequest();
    xhr.open('POST', cfg.href, true);
    xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
    xhr.upload.onprogress = function(event) {
      if (event.lengthComputable)
        progress.val(Math.round(event.loaded * 100 / event.total));
    };
    xhr.onload = function() {
      var result = null;
      try {
        result = JSON.parse(xhr.responseText);
      } catch (e) {
        result = null;
      }
      if (xhr.status === 200 && result && result.ok) {
        succeeded++;
      } else {
        failures.push(file.name + ': ' +
                      ((result && result.message) ||
                       _("Upload failed")));
      }
    };
    xhr.onerror = function() {
      failures.push(file.name + ': ' + _("Network error"));
    };
    xhr.onloadend = function() {
      uploading = false;
      uploadNext();
    };
    xhr.send(form);
  }

  function finish() {
    if (failures.length) {
      showNotice(failures.join('\n'), true);
    } else {
      showNotice(_("Attached %(count)s file(s)", {count: succeeded}), false);
      noticeTimer = setTimeout(function() { statusBox.hide(); }, 3000);
    }
    if (succeeded) {
      refreshList();
    }
    succeeded = 0;
    failures = [];
  }

  // Replace the attachment list with the fresh one from the server,
  // keeping the heading node so that its folding handler stays bound.
  function refreshList() {
    if (refreshRequest)
      refreshRequest.abort();
    refreshRequest = $.ajax({
      url: window.location.href,
      dataType: 'html',
      cache: false
    });
    refreshRequest.done(function(html) {
      var doc = new DOMParser().parseFromString(html, 'text/html');
      var fresh = doc.getElementById('attachments');
      var freshList = fresh && fresh.querySelector('div.attachments');
      var freshCount = fresh && fresh.querySelector('h3 .trac-count');
      if (!freshList || !freshCount) {
        showRefreshWarning();
        return;
      }
      var currentList = $(target).children('div.attachments').get(0);
      target.replaceChild(document.importNode(freshList, true), currentList);
      $(target).children('h3').find('.trac-count').text(freshCount.textContent);
      refreshWarning.hide();
    }).fail(function(xhr, status) {
      if (status !== 'abort')
        showRefreshWarning();
    }).always(function() {
      refreshRequest = null;
    });
  }

  function showRefreshWarning() {
    refreshWarning
      .text(_("Could not refresh the attachment list. Reload the page to update it."))
      .show();
  }

  $(target).on('dragenter', function(event) {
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
    if (files && files.length)
      enqueue(files);
  });
});
