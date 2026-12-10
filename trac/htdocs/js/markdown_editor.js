// Switch the format (Trac Wiki or Markdown) of the ticket text editors.
//
// The server converts the draft (see TicketModule._send_converted_text), the
// format that is submitted is kept in the hidden "<name>_format" input.

(function($) {

  function setupSwitch(sw) {
    var $sw = $(sw);
    var form = $sw.closest("form");
    var name = $sw.data("field");
    var textarea = form.find("textarea[name='" + name + "']")[0];
    if (!textarea)
      return;
    var $textarea = $(textarea);
    var hidden = $sw.find("input[name='" + name + "_format']");
    var baseline = $sw.find("input[name='markdown_baseline_" + name + "']");
    var error = $sw.find(".trac-format-error");
    var buttons = $sw.find(".trac-format-button");
    var pending = 0;

    var fieldNames = {field_description: "description",
                      comment: "comment", edited_comment: "edited_comment"};

    function showFormat(format) {
      hidden.val(format);
      buttons.each(function() {
        $(this).attr("aria-pressed",
                     $(this).data("format") === format ? "true" : "false");
      });
      // the Wiki toolbar is only useful for Trac Wiki
      $textarea.prevAll(".wikitoolbar").first()
               .toggle(format !== "markdown");
    }

    function showError(messages) {
      error.empty();
      $.each(messages, function(i, message) {
        $("<div>").text(message).appendTo(error);
      });
      error.show();
    }

    function clearError() {
      error.hide().empty();
    }

    buttons.on("click", function() {
      var format = $(this).data("format");
      // Clicking the active format cancels a conversion to the other one.
      var request = ++pending;
      if (format === hidden.val())
        return false;
      var sent = textarea.value;
      var data = {
        __FORM_TOKEN: form.find("input[name='__FORM_TOKEN']").val(),
        convert_field: fieldNames[name],
        convert_format: format,
        convert_text: sent,
        convert_baseline: baseline.val()
      };
      var cnum = form.find("input[name='cnum_edit']").val();
      if (cnum !== undefined)
        data.convert_cnum = cnum;
      $.ajax({
        type: "POST", url: form.attr("action"), data: data,
        dataType: "json",
        success: function(reply) {
          // ignore the answer if the draft was edited meanwhile
          if (request !== pending || textarea.value !== sent)
            return;
          if (reply.ok) {
            clearError();
            textarea.value = reply.text;
            baseline.val(reply.baseline || "");
            showFormat(reply.format);
            // let the automatic preview know
            $textarea.trigger("change");
          } else {
            showError(reply.errors);
          }
        },
        error: function() {
          if (request === pending && textarea.value === sent)
            showError([_("The text could not be converted.")]);
        }
      });
      return false;
    });

    // a new edit invalidates a pending conversion and the old reason
    $textarea.on("input", function() {
      pending++;
      clearError();
    });
    $textarea.on("trac:restore-wiki", function() {
      pending++;
      clearError();
      baseline.val("");
      showFormat("wiki");
    });

    // the toolbar is added when the page is ready
    showFormat(hidden.val());
    $(window).on("load", function() { showFormat(hidden.val()); });
  }

  $(function() {
    $(".trac-format-switch").each(function() { setupSwitch(this); });
  });

})(jQuery);
