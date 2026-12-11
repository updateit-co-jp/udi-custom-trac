(function($){

  /* Adapted from http://www.kryogenix.org/code/browser/searchhi/ */
  $.fn.highlightText = function(text, className, caseSensitive) {
    if (!text)
      return this;
    var literal = text.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
    var matcher = new RegExp(literal, caseSensitive ? "g" : "giu");
    function highlight(node) {
      if (node.nodeType == 3) { // Node.TEXT_NODE
        var parent = node.parentNode;
        if ($(parent).hasClass(className))
          return;
        var val = node.nodeValue;
        matcher.lastIndex = 0;
        var match = matcher.exec(val);
        if (!match)
          return;
        var fragment = document.createDocumentFragment();
        var start = 0;
        do {
          fragment.appendChild(document.createTextNode(val.slice(start, match.index)));
          var span = document.createElement("span");
          span.className = className;
          span.appendChild(document.createTextNode(match[0]));
          fragment.appendChild(span);
          start = matcher.lastIndex;
        } while ((match = matcher.exec(val)));
        fragment.appendChild(document.createTextNode(val.slice(start)));
        parent.replaceChild(fragment, node);
      } else if (!$(node).is("button, select, textarea")) {
        // Iterate the original children: replacing a text node changes the live NodeList.
        $.each(Array.from(node.childNodes), function() { highlight(this) });
      }
    }
    return this.each(function() { highlight(this) });
  };

  $(function() {
    $("#fullsearch .filters").exclusiveOnClick(":checkbox, :checkbox + label");

    $("#trac-search-excerpts").on("change", function() {
      $("#results .result-excerpt").prop("hidden", !this.checked);
      var options = this.dataset;
      if (options.cookieValue) {
        var cookie = options.cookieName + "=" +
                     (this.checked ? options.cookieValue : "") +
                     "; Path=" + options.cookiePath + "; SameSite=Lax";
        if (!this.checked || Number(options.cookieLifetime) > 0) {
          cookie += "; Max-Age=" +
                    (this.checked ? options.cookieLifetime : "0");
        }
        if (options.cookieSecure === "1") cookie += "; Secure";
        document.cookie = cookie;
      } else {
        // Carry the current choice across navigation without a login cookie.
        var name = this.name;
        var checked = this.checked;
        function excerptUrl(href) {
          var url = new URL(href, document.baseURI);
          if (checked) {
            url.searchParams.set(name, "on");
          } else {
            url.searchParams.delete(name);
          }
          return url.href;
        }
        history.replaceState(history.state, "", excerptUrl(window.location.href));
        $("#content.search .paging a, link[rel=next], link[rel=prev]").each(function() {
          this.href = excerptUrl(this.href);
        });
      }
    });

    var elems = $(".searchable");
    if (!elems.length) return;

    function getSearchTerms(url) {
      if (!url) return [];
      var params = new URL(url).searchParams;
      for (var [name, query] of params) {
        if (name == "q" || name == "p") { // q= for Google, p= for Yahoo
          if (query[0] == "!") query = query.slice(1);
          var terms = [];
          $.each(query.split(/(".*?"|'.*?'|\s+)/), function() {
            if (terms.length < 10) {
              var term = this.replace(/^\s+$/, "")
                         .replace(/^['"]/, "")
                         .replace(/['"]$/, "");
              if (term.length >= 3)
                terms.push(term);
            }
          });
          return terms;
        }
      }
      return [];
    }

    var terms = getSearchTerms(document.URL);
    if (!terms.length) terms = getSearchTerms(document.referrer);
    if (terms.length) {
      $.each(terms, function(idx) {
        elems.highlightText(this.toLowerCase(), "searchword" + (idx % 5));
      });
    } else {
      function scrollToHashSearchMatch() {
        var h = window.location.hash;
        var direction = h[1];
        var case_insensitive = h.match(/\/i$/);
        if (direction == '/' || direction == '?') {
          var hterm = h.substr(2);
          if (case_insensitive)
            hterm = hterm.substr(0, hterm.length - 2).toLowerCase();
          $('.searchword0').each(function() {
            $(this).after($(this).html()).remove();
          });
          elems.highlightText(hterm, "searchword0", !case_insensitive);
          var hmatches = $('.searchword0');
          if (direction == '?')
            hmatches = hmatches.last();
          hmatches.first().each(function() {
            var offset = $(this).offset().top;
            window.scrollTo(0, offset);
          });
        }
      }
      window.onhashchange = scrollToHashSearchMatch;
      scrollToHashSearchMatch();
    }
  });

})(jQuery);
