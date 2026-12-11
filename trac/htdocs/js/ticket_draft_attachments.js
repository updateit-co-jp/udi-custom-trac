/* Drop files onto the description while creating a ticket.
 * Copyright (c) 2006-2026 update it, Inc. All rights reserved.
 */
jQuery(function($) {
  var cfg = window.ticket_draft_attachments;
  var editor = document.getElementById("field-description");
  if (!cfg || !editor || !editor.form || !window.FormData || !window.fetch)
    return;

  var form = editor.form;
  var files = [];
  var busy = false;
  var panel = $("<div class='trac-draft-attachments'></div>")
    .insertAfter(editor);
  var list = $("<ul></ul>").appendTo(panel).hide();
  $("<p></p>").text(
    _("Drop files here to attach them when the ticket is created.")).appendTo(panel);
  var status = $("<p role='status' class='attachment-dnd-status'></p>")
    .appendTo(panel).hide();

  function message(text, error) {
    status.text(text).toggleClass("error", !!error).toggle(!!text);
  }

  function renderFiles() {
    list.empty().toggle(files.length !== 0);
    files.forEach(function(file, index) {
      var ext = file.name.split(".").pop().toLowerCase();
      var image = file.name.indexOf(".") !== -1 &&
                  cfg.image_extensions.indexOf(ext) !== -1;
      var label = image ? _("Image: %(filename)s", {filename: file.name}) :
                          _("Attachment: %(filename)s", {filename: file.name});
      var item = $("<li></li>").text(label + " ").appendTo(list);
      $("<button type='button'></button>").text(_("Remove"))
        .attr("aria-label", _("Remove %(filename)s", {filename: file.name}))
        .on("click", function() {
          files.splice(index, 1);
          message("");
          renderFiles();
        }).appendTo(item);
    });
  }

  function hasFiles(event) {
    return event.dataTransfer &&
           Array.prototype.indexOf.call(event.dataTransfer.types, "Files") !== -1;
  }

  $(window).on("dragover drop", function(event) {
    if (hasFiles(event.originalEvent))
      event.preventDefault();
  });
  $(editor).on("dragover", function(event) {
    if (!hasFiles(event.originalEvent))
      return;
    event.preventDefault();
    if (!busy && !editor.readOnly) {
      event.originalEvent.dataTransfer.dropEffect = "copy";
      $(editor).addClass("trac-editor-file-drop");
    }
  }).on("dragleave drop", function(event) {
    $(editor).removeClass("trac-editor-file-drop");
    if (event.type !== "drop" || !hasFiles(event.originalEvent))
      return;
    event.preventDefault();
    if (busy || editor.readOnly)
      return;

    var errors = [];
    Array.from(event.originalEvent.dataTransfer.files).forEach(function(file) {
      if (!file.size)
        errors.push(_("Can't upload empty file") + ": " + file.name);
      else if (cfg.max_size >= 0 && file.size > cfg.max_size)
        errors.push(_("File exceeds the maximum attachment size") + ": " + file.name);
      else if (files.length >= cfg.max_count) {
        var limit = _("Too many files selected for this ticket (maximum %(count)s).",
                      {count: cfg.max_count});
        if (errors.indexOf(limit) === -1)
          errors.push(limit);
      } else
        files.push(file);
    });
    message(errors.join("\n"), errors.length > 0);
    renderFiles();
  });

  // A full navigation can't restore local File objects on preview or on
  // a validation error. Keep this form and its queue until creation succeeds.
  form.addEventListener("submit", function(event) {
    if (!files.length)
      return;
    event.preventDefault();
    event.stopImmediatePropagation();
    $(form).removeClass("trac-submit-is-disabled").off("submit.prevent-submit");
    if (busy)
      return;

    var data = new FormData(form);
    var preview = event.submitter && event.submitter.name === "preview";
    var requestHref = form.getAttribute("action");
    if (preview) {
      data.append("preview", "1");
    } else {
      data.append("submit_editor_attachments", "1");
      files.forEach(function(file) {
        data.append("editor_attachment", file, file.name);
      });
    }

    busy = true;
    var controls = $(form).find(":input:enabled");
    controls.prop("disabled", true);
    message(preview ? _("Loading…") : _("Creating ticket and uploading attachments…"));
    function unlock() {
      busy = false;
      controls.prop("disabled", false);
    }

    fetch(requestHref, {
      method: "POST", body: data, credentials: "same-origin",
      headers: {"X-Requested-With": "XMLHttpRequest"}
    }).then(function(response) {
      if (preview) {
        if (!response.ok || response.redirected)
          throw new Error();
        return response.text().then(function(html) {
          var reply = $(html);
          if (!reply.filter("#ticket").length)
            throw new Error();
          $("#ticket").replaceWith(reply);
          message("");
          unlock();
        });
      }
      return response.json().then(function(result) {
        if (!result.ok) {
          message((result.errors || []).join("\n") || _("Upload failed"), true);
          unlock();
          return;
        }
        if (result.notices && result.notices.length)
          window.alert(result.notices.join("\n"));
        window.location.assign(result.href);
      });
    }).catch(function() {
      message(preview ? _("The preview could not be loaded.") :
              _("Could not confirm ticket creation. Check whether it was created before trying again."),
              true);
      unlock();
    });
  }, true);
});
