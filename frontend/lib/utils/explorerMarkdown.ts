import type { Element, Nodes, Root } from "hast";
import type { Options as ReactMarkdownOptions } from "react-markdown";
import rehypeKatex, { type Options as KatexPluginOptions } from "rehype-katex";
import rehypeRaw from "rehype-raw";
import rehypeSanitize, {
  defaultSchema,
  type Options as SanitizeSchema,
} from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

type PluginList = NonNullable<ReactMarkdownOptions["remarkPlugins"]>;

const CODE_CLASS = /^(?:language-[A-Za-z0-9_+-]+|math-inline|math-display)$/;

/**
 * Sanitization allowlist for the reading view. Ordinary Markdown and GFM
 * elements remain available, while HTML formatting is attribute-free and
 * code only retains fenced-language and math marker classes.
 */
export const explorerSanitizeSchema: SanitizeSchema = {
  ancestors: defaultSchema.ancestors,
  attributes: {
    a: [
      "href",
      "title",
      "id",
      "ariaDescribedBy",
      "ariaLabel",
      "ariaLabelledBy",
      "dataFootnoteBackref",
      "dataFootnoteRef",
      ["className", "data-footnote-backref"],
    ],
    blockquote: [],
    br: [],
    code: [["className", CODE_CLASS]],
    del: [],
    em: [],
    h1: [],
    h2: ["id", ["className", "sr-only"]],
    h3: [],
    h4: [],
    h5: [],
    h6: [],
    hr: [],
    i: [],
    img: ["alt"],
    input: [["disabled", true], ["type", "checkbox"], "checked"],
    li: ["id", ["className", "task-list-item"]],
    ol: ["start", ["className", "contains-task-list"]],
    p: [],
    pre: [],
    section: ["dataFootnotes", ["className", "footnotes"]],
    strong: [],
    sub: [],
    sup: [],
    table: ["ariaLabel"],
    tbody: [],
    td: ["align"],
    tfoot: [],
    th: ["align"],
    thead: [],
    tr: [],
    u: [],
    ul: [["className", "contains-task-list"]],
  },
  clobber: ["id", "name"],
  clobberPrefix: "user-content-",
  protocols: { href: ["http", "https", "mailto"] },
  required: { input: { disabled: true, type: "checkbox" } },
  strip: ["script", "style"],
  tagNames: [
    "a",
    "blockquote",
    "br",
    "code",
    "del",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "i",
    "img",
    "input",
    "li",
    "ol",
    "p",
    "pre",
    "section",
    "strong",
    "sub",
    "sup",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "tr",
    "u",
    "ul",
  ],
};

/**
 * KaTeX is not a complete TeX runtime. Disable trust and cap both macro
 * expansion and user-specified sizes; invalid input falls back to source text.
 */
export const explorerKatexOptions: KatexPluginOptions = {
  trust: false,
  strict: "ignore",
  errorColor: "var(--color-destructive)",
  maxExpand: 1000,
  maxSize: 20,
};

function normalizeBold(node: Root | Element): void {
  for (const child of node.children) {
    if (child.type !== "element") continue;
    if (child.tagName === "b" || child.tagName === "bold") {
      child.tagName = "strong";
    }
    normalizeBold(child);
  }
}

/** Converts raw bold tags to semantic strong before sanitization. */
export function normalizeExplorerFormatting() {
  return (tree: Nodes): void => {
    if (tree.type === "root" || tree.type === "element") {
      normalizeBold(tree);
    }
  };
}

/** Keep fenced code literal, including fences explicitly labeled `math`. */
export function preserveExplorerCode() {
  return (tree: Nodes): void => {
    function visit(node: Root | Element): void {
      for (const child of node.children) {
        if (child.type !== "element") continue;
        if (child.tagName === "pre") {
          for (const code of child.children) {
            if (code.type !== "element" || code.tagName !== "code") continue;
            const classes = code.properties.className;
            if (Array.isArray(classes) && classes.includes("language-math") && !classes.includes("math-display")) {
              code.properties.className = classes.map((name) => name === "language-math" ? "language-text" : name);
            }
          }
        }
        visit(child);
      }
    }
    if (tree.type === "root" || tree.type === "element") visit(tree);
  };
}

/** Scope sanitized IDs and reconcile local fragments with the clobber prefix. */
export function scopeExplorerFootnotes(prefix: string) {
  const scope = Array.from(prefix, (character) => character.codePointAt(0)!.toString(16)).join("-");
  return (tree: Nodes): void => {
    if (tree.type !== "root" && tree.type !== "element") return;
    const elements: Element[] = [];
    function visit(node: Root | Element): void {
      for (const child of node.children) {
        if (child.type !== "element") continue;
        elements.push(child);
        visit(child);
      }
    }
    visit(tree);
    const ids = new Map<string, string>();
    for (const element of elements) {
      const id = element.properties.id;
      if (typeof id !== "string") continue;
      const scoped = `user-content-explorer-${scope}-${id}`;
      ids.set(id, scoped);
      element.properties.id = scoped;
    }
    for (const element of elements) {
      const properties = element.properties;
      if (element.tagName !== "a") continue;
      const href = properties.href;
      if (typeof href === "string" && href.startsWith("#")) {
        let fragment = href.slice(1);
        try {
          fragment = decodeURIComponent(fragment);
        } catch {
          // Keep malformed fragments unchanged.
        }
        const destination = ids.get(`user-content-${fragment}`);
        if (destination) properties.href = `#${encodeURIComponent(destination)}`;
      }
      const describedBy = properties.ariaDescribedBy;
      if (Array.isArray(describedBy)) {
        properties.ariaDescribedBy = describedBy.map((id) =>
          typeof id === "string" ? ids.get(`user-content-${id}`) ?? id : id,
        );
      }
    }
  };
}

type PreviewNode = {
  type: string;
  children?: PreviewNode[];
  position?: { start: { offset?: number }; end: { offset?: number } };
  value?: string;
};

function preservePricePairs() {
  return (tree: PreviewNode, file: { toString(): string }): void => {
    const source = file.toString();
    function visit(parent: PreviewNode): void {
      parent.children?.forEach((node, index, siblings) => {
        if (node.children) visit(node);
        if (node.type !== "inlineMath") return;
        const start = node.position?.start.offset;
        const end = node.position?.end.offset;
        if (start === undefined || end === undefined) return;
        // In "$5 and $10", remark treats the second currency sign as a closing delimiter.
        const raw = source.slice(start, end);
        if (/^\$\d[\d,.]*\s[^$\n]*\$$/.test(raw) && /\d/.test(source.charAt(end))) {
          siblings[index] = { type: "text", value: raw, position: node.position };
        }
      });
    }
    visit(tree);
  };
}

export const explorerRemarkPlugins: PluginList = [remarkGfm, remarkMath, preservePricePairs];

export function explorerRehypePlugins(prefix: string): PluginList {
  return [
    rehypeRaw,
    normalizeExplorerFormatting,
    [rehypeSanitize, explorerSanitizeSchema],
    [scopeExplorerFootnotes, prefix],
    preserveExplorerCode,
    [rehypeKatex, explorerKatexOptions],
  ];
}
