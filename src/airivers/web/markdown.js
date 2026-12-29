"use strict";

// A small Markdown renderer. It builds DOM nodes and only ever sets textContent,
// so nothing a model writes can turn into HTML or script.
function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function copyButton(text) {
  const button = element("button", "copy", "Copy");
  button.type = "button";
  button.onclick = async () => {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = "Copy"; }, 1500);
  };
  return button;
}

const INLINE = /(`[^`\n]+`)|\*\*((?:[^*\n]|\*(?!\*))+)\*\*|(?<![\w*])\*([^*\s](?:[^*\n]*[^*\s])?)\*(?![\w*])|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/;

function inline(parent, text) {
  let match;
  while ((match = INLINE.exec(text))) {
    const [whole, code, bold, italic, label, url] = match;
    parent.append(text.slice(0, match.index));
    if (code) {
      parent.append(element("code", "", code.slice(1, -1)));
    } else if (url) {
      const link = element("a", "", label);
      link.href = url;
      link.title = url; // shows where the link really goes
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      parent.append(link);
    } else {
      const node = element(bold ? "strong" : "em");
      inline(node, bold || italic);
      parent.append(node);
    }
    text = text.slice(match.index + whole.length);
  }
  parent.append(text);
  return parent;
}

const FENCE = /^\s*```/;
const HEADING = /^(#{1,6})\s+(.*)$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const QUOTE = /^\s*>\s?/;
const DIVIDER = /^\s*\|?(\s*:?-+:?\s*\|)+\s*(:?-+:?\s*)?$/;
const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());

function startsBlock(lines, i) {
  const line = lines[i];
  return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || ITEM.test(line)
    || QUOTE.test(line) || (line.includes("|") && DIVIDER.test(lines[i + 1] || ""));
}

function renderList(lines, start) {
  const root = [];
  const open = []; // lists still being filled, outermost first
  let i = start;
  for (; i < lines.length; i++) {
    const match = ITEM.exec(lines[i]);
    if (!match) {
      // An indented line continues the previous item.
      if (/^\s{2,}\S/.test(lines[i]) && !FENCE.test(lines[i])) {
        inline(open.at(-1).list.lastElementChild, ` ${lines[i].trim()}`);
        continue;
      }
      break;
    }
    const [, indent, marker, text] = match;
    const tag = /\d/.test(marker) ? "ol" : "ul";
    while (open.length && indent.length < open.at(-1).indent) open.pop();
    let level = open.at(-1);
    if (level && indent.length === level.indent && level.list.localName !== tag) {
      open.pop();
      level = open.at(-1);
    }
    if (!level || indent.length > level.indent) {
      const list = element(tag);
      if (tag === "ol") list.start = parseInt(marker, 10);
      if (level) level.list.lastElementChild.append(list);
      else root.push(list);
      open.push({ indent: indent.length, list });
      level = open.at(-1);
    }
    level.list.append(inline(element("li"), text));
  }
  return [root, i];
}

function renderMarkdown(target, source) {
  target.replaceChildren();
  const lines = source.replace(/\r/g, "").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let match;
    if (FENCE.test(line)) {
      const indent = line.indexOf("`");
      const code = [];
      for (i++; i < lines.length && !FENCE.test(lines[i]); i++) {
        code.push(lines[i].slice(0, indent).trim() ? lines[i] : lines[i].slice(indent));
      }
      i++;
      const box = element("div", "code");
      box.append(copyButton(code.join("\n")), element("pre", "", code.join("\n")));
      target.append(box);
    } else if (!line.trim()) {
      i++;
    } else if ((match = HEADING.exec(line))) {
      target.append(inline(element(`h${Math.min(match[1].length + 2, 6)}`), match[2]));
      i++;
    } else if (RULE.test(line)) {
      target.append(element("hr"));
      i++;
    } else if (ITEM.test(line)) {
      const [lists, next] = renderList(lines, i);
      target.append(...lists);
      i = next;
    } else if (QUOTE.test(line)) {
      const quote = [];
      for (; i < lines.length && QUOTE.test(lines[i]); i++) quote.push(lines[i].replace(QUOTE, ""));
      target.append(inline(element("blockquote"), quote.join("\n")));
    } else if (line.includes("|") && DIVIDER.test(lines[i + 1] || "")) {
      const table = element("table");
      const row = (tag, text) => {
        const tr = element("tr");
        tr.append(...cells(text).map((cell) => inline(element(tag), cell)));
        table.append(tr);
      };
      row("th", line);
      for (i += 2; i < lines.length && lines[i].includes("|"); i++) row("td", lines[i]);
      const scroll = element("div", "table");
      scroll.append(table);
      target.append(scroll);
    } else {
      const paragraph = [line];
      for (i++; i < lines.length && lines[i].trim() && !startsBlock(lines, i); i++) paragraph.push(lines[i]);
      target.append(inline(element("p"), paragraph.join("\n")));
    }
  }
}
