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
 *   { href: upload URL, refresh_href: attachment-list URL, max_size: bytes or -1,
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

  var comment = document.getElementById('comment');
  var pendingInsertions = 0;
  var queue = [];
  var uploading = false;
  var succeeded = 0;
  var failures = [];
  // State of the files that came from the inline panel in this batch
  var panelUsed = false;
  var panelFailed = false;
  var panelDone = [];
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
  function enqueue(files, fields, fromPanel, editor) {
    clearTimeout(noticeTimer);
    if (fromPanel)
      panelUsed = true;
    var tooLarge = [];
    $.each(files, function(i, file) {
      if (cfg.max_size >= 0 && file.size > cfg.max_size) {
        tooLarge.push(file.name);
        if (fromPanel)
          panelFailed = true;
        return;
      }
      if (file.size === 0) {
        failures.push(_("Can't upload empty file") + ': ' + file.name);
        if (fromPanel)
          panelFailed = true;
        return;
      }
      if (editor)
        pendingInsertions++;
      queue.push({file: file, fields: fields || {},
                  fromPanel: !!fromPanel, editor: editor});
    });
    $.each(tooLarge, function(i, name) {
      failures.push(_("File exceeds the maximum attachment size") +
                    ': ' + name);
    });
    uploadNext();
  }

  var insertWarning = $("<p class='attachment-dnd-status error' role='status'></p>")
    .hide();
  if (comment)
    insertWarning.insertAfter(comment);

  function insertUploadedFile(editor, result) {
    var observer, timer, settled = false;
    function settle(shouldInsert) {
      if (settled)
        return;
      settled = true;
      clearTimeout(timer);
      if (observer)
        observer.disconnect();
      try {
        if (!shouldInsert || !editor.isConnected || editor.disabled)
          throw new Error();
        var ext = result.filename.split('.').pop().toLowerCase();
        result.image = cfg.image_extensions.indexOf(ext) !== -1 &&
                       result.filename.indexOf('.') !== -1;
        $(editor).triggerHandler('trac:attachment-uploaded', [result]);
      } catch (e) {
        insertWarning.text(_("Attached %(file)s, but could not insert it. Use the attachment menu to insert it without uploading again.",
                            {file: result.filename})).show();
      } finally {
        pendingInsertions--;
      }
    }

    if (!editor.readOnly) {
      settle(true);
      return;
    }
    // Wait briefly for an in-flight format switch, but never lock comment
    // submission indefinitely if the editor is replaced or stays read-only.
    try {
      observer = new MutationObserver(function() {
        if (!editor.readOnly)
          settle(true);
      });
      observer.observe(editor, {attributes: true, attributeFilter: ['readonly']});
      timer = setTimeout(function() { settle(false); }, 5000);
    } catch (e) {
      settle(false);
    }
  }

  if (comment && comment.form) {
    comment.form.addEventListener('submit', function(event) {
      if (pendingInsertions) {
        event.preventDefault();
        event.stopImmediatePropagation();
        $(this).removeClass('trac-submit-is-disabled').off('submit.prevent-submit');
        showNotice(_("Wait until the files have been attached."), false);
      }
    }, true);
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
    if (entry.editor)
      xhr.timeout = 120000;
    xhr.upload.onprogress = function(event) {
      if (event.lengthComputable)
        progress.val(Math.round(event.loaded * 100 / event.total));
    };
    var attached = false;
    xhr.onload = function() {
      var result = null;
      try {
        result = JSON.parse(xhr.responseText);
      } catch (e) {
        result = null;
      }
      if (xhr.status === 200 && result && result.ok) {
        succeeded++;
        if (entry.editor && result.href && result.raw_href) {
          attached = true;
          insertUploadedFile(entry.editor, result);
        }
        if (entry.fromPanel)
          panelDone.push(file);
      } else {
        if (entry.fromPanel)
          panelFailed = true;
        failures.push(file.name + ': ' +
                      ((result && result.message) ||
                       _("Upload failed")));
      }
    };
    xhr.onerror = function() {
      if (entry.fromPanel)
        panelFailed = true;
      failures.push(file.name + ': ' + _("Network error"));
    };
    xhr.ontimeout = function() {
      if (entry.fromPanel)
        panelFailed = true;
      failures.push(file.name + ': ' +
                    _("Upload timed out. Check the attachment list before retrying."));
    };
    var finished = false;
    xhr.onloadend = function() {
      if (finished)
        return;
      finished = true;
      if (entry.editor && !attached)
        pendingInsertions--;
      uploading = false;
      uploadNext();
    };
    try {
      xhr.send(form);
    } catch (e) {
      xhr.onerror();
      xhr.onloadend();
    }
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
    if (panelUsed) {
      setPanelBusy(false);
      if (panelFailed)
        keepUnsentFiles();
      else
        closePanel(true);
    }
    succeeded = 0;
    failures = [];
    panelUsed = panelFailed = false;
    panelDone = [];
  }

  // Replace the attachments (list and download link) with the fresh ones
  // from the server. The heading node and the upload forms are kept, so
  // that the folding handler stays bound and the panel keeps its state.
  function isUploadForm(node) {
    return node.nodeType === 1 &&
           (node.id === 'attachfile' ||
            $(node).is('form.attachfile-inline'));
  }

  function applyFreshList(html) {
    var doc = new DOMParser().parseFromString(html, 'text/html');
    var fresh = doc.getElementById('attachments');
    var freshList = fresh && fresh.querySelector('div.attachments');
    var freshCount = fresh && fresh.querySelector('h3 .trac-count');
    var currentList = $(target).children('div.attachments').get(0);
    var anchor = currentList && document.getElementById('attachfile');
    if (!freshList || !freshCount || !anchor || anchor.parentNode !== currentList)
      return false;
    $.each(Array.prototype.slice.call(currentList.childNodes), function(i, node) {
      if (!isUploadForm(node))
        currentList.removeChild(node);
    });
    $.each(Array.prototype.slice.call(freshList.childNodes), function(i, node) {
      if (!isUploadForm(node))
        currentList.insertBefore(document.importNode(node, true), anchor);
    });
    var freshButton = freshList.querySelector('#attachfilebutton');
    var button = document.getElementById('attachfilebutton');
    if (freshButton && button)
      button.value = freshButton.value;
    $(target).children('h3').find('.trac-count').text(freshCount.textContent);
    return true;
  }

  // Plain fetch(): $.ajax would send X-Requested-With, for which the
  // ordinary ticket navigation returns a preview fragment for that header.
  function refreshList() {
    if (refreshRequest)
      refreshRequest.abort();
    var controller = new AbortController();
    var request = refreshRequest = controller;
    fetch(cfg.refresh_href || window.location.href, {
      credentials: 'same-origin',
      cache: 'no-store',
      signal: controller.signal
    }).then(function(response) {
      if (!response.ok)
        throw new Error(response.status);
      return response.text();
    }).then(function(html) {
      if (applyFreshList(html))
        refreshWarning.hide();
      else
        showRefreshWarning();
    }).catch(function(error) {
      if (!error || error.name !== 'AbortError')
        showRefreshWarning();
    }).then(function() {
      if (refreshRequest === request)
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

  // After a partial failure, leave only the files that were not uploaded
  // selected, so that sending the panel again does not duplicate them.
  function keepUnsentFiles() {
    var input = panel().find('input[type=file]').get(0);
    if (!input || !panelDone.length)
      return;
    try {
      var transfer = new DataTransfer();
      $.each(input.files, function(i, file) {
        if ($.inArray(file, panelDone) === -1)
          transfer.items.add(file);
      });
      input.files = transfer.files;
    } catch (e) {
      // keep the selection as it is
    }
  }

  // While files from the panel are being uploaded the panel is locked, so
  // that it cannot be submitted twice, edited or reset; the completion
  // handling then always applies to the form as it was submitted.
  function setPanelBusy(busy) {
    panel().data('busy', busy).find(':input').prop('disabled', busy);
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
    if ($(form).data('busy'))
      return;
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
    setPanelBusy(true);
    enqueue(files, fields, true);
  });

  // The file input of the inline panel, if `node` is it or its label
  function fileFieldAt(node) {
    var label = $(node).closest('form.attachfile-inline label');
    var input = $(node).is('input[type=file]') ? $(node) :
                label.find('input[type=file]');
    return input.length ? input.get(0) : null;
  }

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
    // Dropped on the file field of the inline panel: only select the
    // files; they are uploaded with the other fields by "Add attachment".
    var input = fileFieldAt(event.target);
    if (input) {
      if (input.disabled)
        return;
      input.files = files;
      $(input).trigger('change');
      return;
    }
    if (event.target === comment && !comment.disabled && !comment.readOnly)
      enqueue(files, null, false, comment);
    else
      enqueue(files);
  });
});
