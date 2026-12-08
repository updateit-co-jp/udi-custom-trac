/* Drag-and-drop attachment upload for the ticket view.
 *
 * Copyright (c) 2006-2026 update it, Inc.
 * All rights reserved.
 *
 * Files dropped anywhere onto the page content are uploaded one by one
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
  // Files can be dropped anywhere in the page content; the attachment
  // section only shows the status, the hint and the refreshed list.
  var zone = document.getElementById('content') || document.body;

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
    $(zone).toggleClass('attachment-dnd-active', active);
    dropHint.toggle(active);
  }

  function showNotice(text, isError) {
    statusBox.toggleClass('error', isError).text(text).show();
  }

  // `fields` are additional form fields (description, author, replace)
  // sent with every file of this batch.
  function enqueue(files, fields) {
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
      queue.push({file: file, fields: fields || {}});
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
    var entry = queue.shift();
    if (!entry) {
      finish();
      return;
    }
    var file = entry.file;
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
    $.each(entry.fields, function(name, value) {
      form.append(name, value);
    });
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
    if (!failures.length)
      closePanel(true);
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

  // Never let the browser open a file that is dropped outside the zone
  // Inline upload panel opened by the "Attach file" button. The panel lives
  // in the attachment list, which is replaced after an upload, so the
  // handlers are delegated from the stable #attachments element.
  function panel() {
    return $(target).find('form.attachfile-inline');
  }

  function closePanel(reset) {
    var form = panel();
    if (reset && form.length)
      form[0].reset();
    form.prop('hidden', true);
  }

  $(target).on('submit', '#attachfile', function(event) {
    var form = panel();
    if (!form.length)
      return;  // fall back to the separate attachment page
    event.preventDefault();
    form.prop('hidden', !form.prop('hidden'));
    if (!form.prop('hidden'))
      form.find('input[type=file]').focus();
  }).on('click', '.attachfile-cancel', function() {
    closePanel(true);
  }).on('submit', 'form.attachfile-inline', function(event) {
    event.preventDefault();
    var form = this;
    var files = form.elements['attachment'].files;
    if (!files || !files.length) {
      showNotice(_("No file uploaded"), true);
      return;
    }
    var fields = {};
    $.each(['description', 'author'], function(i, name) {
      if (form.elements[name])
        fields[name] = form.elements[name].value;
    });
    if (form.elements['replace'] && form.elements['replace'].checked)
      fields['replace'] = 'on';
    enqueue(files, fields);
  });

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
    if (files && files.length)
      enqueue(files);
  });
});
