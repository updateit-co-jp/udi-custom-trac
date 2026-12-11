(function($){

  window.addWikiFormattingToolbar = function(textarea) {
    if ((document.selection == undefined)
     && (textarea.setSelectionRange == undefined)) {
      return;
    }

    var $textarea = $(textarea);
    var toolbar = document.createElement("div");
    toolbar.className = "wikitoolbar";

    function addButton(type, title, fn, markdownTitle, markdownFn) {
      var a = document.createElement("a");
      a.href = "#";
      a.className = "trac-wikitoolbar-" + type;
      a.title = title;
      var markdown = false;
      function updateFormat() {
        markdown = $textarea.data("trac-format") === "markdown";
        a.title = markdown && markdownTitle ? markdownTitle : title;
      }
      if (markdownFn) {
        $textarea.on("trac:format-changed", updateFormat);
        updateFormat();
      }
      a.onclick = function() {
        if (!textarea.disabled && !textarea.readOnly) {
          if (markdown) {
            markdownFn();
          } else {
            try { fn() } catch (e) { }
          }
        }
        return false;
      };
      a.tabIndex = 400;
      toolbar.appendChild(a);
    }

    function encloseSelection(prefix, suffix) {
      textarea.focus();
      var start, end, sel, scrollPos, subst;
      if (document.selection != undefined) {
        sel = document.selection.createRange().text;
      } else if (textarea.setSelectionRange != undefined) {
        start = textarea.selectionStart;
        end = textarea.selectionEnd;
        scrollPos = textarea.scrollTop;
        sel = textarea.value.substring(start, end);
      }
      if (sel.match(/ $/)) { // exclude ending space char, if any
        sel = sel.substring(0, sel.length - 1);
        suffix = suffix + " ";
      }
      subst = prefix + sel + suffix;
      if (document.selection != undefined) {
        var range = document.selection.createRange().text = subst;
        textarea.caretPos -= suffix.length;
      } else if (textarea.setSelectionRange != undefined) {
        textarea.value = textarea.value.substring(0, start) + subst +
                         textarea.value.substring(end);
        if (sel) {
          textarea.setSelectionRange(start + subst.length, start + subst.length);
        } else {
          textarea.setSelectionRange(start + prefix.length, start + prefix.length);
        }
        textarea.scrollTop = scrollPos;
      }
    }

    function insertMarkdown(prefix, suffix, type) {
      textarea.focus();
      var start = textarea.selectionStart;
      var end = textarea.selectionEnd;
      var selection = textarea.value.substring(start, end);
      var scrollTop = textarea.scrollTop;
      var trailing = "";
      var cursor;
      var selectionLength = 0;
      if (type === "emphasis") {
        // Keep surrounding whitespace outside the emphasis delimiters.
        var leading = selection.match(/^\s*/)[0];
        selection = selection.substring(leading.length);
        trailing = selection.match(/\s*$/)[0];
        selection = selection.substring(0, selection.length - trailing.length);
        prefix = leading + prefix;
        if (!selection) {
          // Bare asterisk delimiters on an empty line form a horizontal rule.
          selection = _("Example");
          cursor = prefix.length;
          selectionLength = selection.length;
        }
      } else if (type === "link") {
        // The Markdown converter requires a plain-text link label.
        selection = selection.replace(/\s*\n\s*/g, " ")
                             .replace(/[\\`*_\[\]<>&|~]/g, "\\$&");
        if (selection)
          cursor = prefix.length + selection.length + suffix.length - 1;
      } else if (type === "code") {
        var runs = selection.match(/`+/g) || [];
        var fence = runs.reduce(function(fence, run) {
          return run.length < fence.length ? fence : run + "`";
        }, "```");
        prefix = "\n\n" + fence + "\n";
        suffix = (selection.endsWith("\n") ? "" : "\n") + fence + "\n\n";
      }
      var before = textarea.value.substring(0, start);
      if ((type === "block" || type === "code") && !before.trim() &&
          (!before || before.endsWith("\n"))) {
        prefix = prefix.replace(/^\n+/, "");
      }
      var text = prefix + selection + suffix + trailing;
      if (cursor === undefined)
        cursor = selection ? text.length : prefix.length;
      textarea.setRangeText(text, start, end);
      textarea.setSelectionRange(start + cursor,
                                 start + cursor + selectionLength);
      textarea.scrollTop = scrollTop;
      $textarea.trigger("input");
    }

    addButton("strong", _("Bold text: **Example**"), function() {
      encloseSelection("**", "**");
    }, null, function() {
      insertMarkdown("**", "**", "emphasis");
    });
    addButton("em", _("Italic text: ''Example''"), function() {
      encloseSelection("''", "''");
    }, _("Italic text: *Example*"), function() {
      insertMarkdown("*", "*", "emphasis");
    });
    addButton("heading", _("Heading: == Example"), function() {
      encloseSelection("\n== ", "", "Heading");
    }, _("Heading: ## Example"), function() {
      insertMarkdown("\n\n## ", "\n\n", "block");
    });
    addButton("link", _("Link: [http://www.example.com/ Example]"), function() {
      encloseSelection("[", "]");
    }, _("Link: [Example](https://example.com/)"), function() {
      insertMarkdown("[", "]()", "link");
    });
    addButton("code", _("Code block: {{{ example }}}"), function() {
      encloseSelection("\n{{{\n", "\n}}}\n");
    }, _("Code block: ```"), function() {
      insertMarkdown("", "", "code");
    });
    addButton("hr", _("Horizontal rule: ----"), function() {
      encloseSelection("\n----\n", "");
    }, _("Horizontal rule: ---"), function() {
      insertMarkdown("\n\n---\n\n", "", "block");
    });
    addButton("np", _("New paragraph"), function() {
      encloseSelection("\n\n", "");
    }, null, function() {
      insertMarkdown("\n\n", "");
    });
    addButton("br", _("Line break: \\\\"), function() {
      encloseSelection("\\\\\n", "");
    }, _("Line break: \\"), function() {
      insertMarkdown("\\\n", "");
    });
    addButton("img", _("Image: [[Image()]]"), function() {
      insertImage(function() { encloseSelection("[[Image(", ")]]"); });
    }, _("Image: ![Example](https://example.com/image.png)"), function() {
      insertImage(function() { insertMarkdown("![", "]()", "link"); });
    });

    function insertImage(insertManually) {
      if (!$textarea.triggerHandler("trac:pick-image", [toolbar, insertManually]))
        insertManually();
    }

    $textarea.before(toolbar);
  }

  // Add toolbar to all <textarea> elements on the page with the class 'wikitext'.
  $(function() {
    $("textarea.wikitext").each(function() { addWikiFormattingToolbar(this) });
  });

})(jQuery);
