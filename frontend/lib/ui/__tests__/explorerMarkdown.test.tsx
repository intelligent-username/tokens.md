import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MarkdownStructureExplorer } from "@/components/convert/MarkdownStructureExplorer";
import { explorerKatexOptions } from "@/lib/utils/explorerMarkdown";

const output = { sessionId: "session-a", fileId: "shared-id", name: "a.md" };

async function openContent(source: string) {
  const user = userEvent.setup();
  const fetcher = vi.fn(async () => source);
  const view = render(<MarkdownStructureExplorer outputs={[output]} fetcher={fetcher} />);
  await user.click(await screen.findByRole("button", { name: "Content" }));
  return { user, fetcher, ...view };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(window, "explorerInjected");
});

describe("Markdown explorer Content rendering", () => {
  it("keeps paired prices literal alongside inline equations", async () => {
    const { container } = await openContent("Pay $5 and $10 then solve $a$ and $5$.");
    expect(container.textContent).toContain("Pay $5 and $10 then solve");
    expect(container.querySelectorAll(".katex")).toHaveLength(2);
  });

  it("typesets inline math, display equations, escaped dollars and literal code", async () => {
    const source = [
      String.raw`Inline $a$ and $a^2 + b^2 = c^2$.`,
      "",
      "$$",
      String.raw`\int_0^1 x^2 \, dx = \frac{1}{3}`,
      "$$",
      "",
      String.raw`Price \$5 and \$10 stay literal.`,
      "",
      "Inline `$not math$` stays literal.",
      "",
      "```tex",
      String.raw`$also_not_math$ + \frac{1}{2}`,
      "```",
      "",
      "```math",
      String.raw`\frac{a}{b}`,
      "```",
    ].join("\n");
    const { container } = await openContent(source);

    expect(container.querySelectorAll(".katex")).toHaveLength(3);
    expect(container.querySelectorAll(".katex-display")).toHaveLength(1);
    expect(container.querySelectorAll(".katex-error")).toHaveLength(0);
    expect(container.querySelector(".katex-display annotation")?.textContent).toContain(
      String.raw`\int_0^1`,
    );
    expect(container.textContent).not.toContain("$a$");

    const price = screen.getByText(/\$5 and \$10 stay literal\./, {
      selector: "p[data-passage-kind='paragraph']",
    });
    expect(price.querySelector(".katex")).toBeNull();
    expect(screen.getByText("$not math$", { selector: "code" })).toBeTruthy();
    expect(container.querySelector("pre code")?.textContent).toContain(
      String.raw`$also_not_math$ + \frac{1}{2}`,
    );
    expect(container.querySelector("pre code .katex")).toBeNull();
    const mathFence = Array.from(container.querySelectorAll("pre code"))
      .find((code) => code.textContent?.includes(String.raw`\frac{a}{b}`));
    expect(mathFence).toBeTruthy();
    expect(mathFence?.querySelector(".katex")).toBeNull();
  });

  it("keeps readable fallbacks for malformed, oversized-loop and untrusted math", async () => {
    const source = [
      String.raw`Broken $\frac{1}{$ fallback.`,
      "",
      String.raw`Loop $\def\loop{\loop}\loop$ fallback.`,
      "",
      String.raw`Trust $\href{javascript:alert(1)}{click}$ disabled.`,
    ].join("\n");
    const { container } = await openContent(source);

    expect(container.querySelectorAll(".katex-error").length).toBeGreaterThanOrEqual(2);
    expect(container.textContent).toContain(String.raw`\frac{1}{`);
    expect(container.textContent).toContain(String.raw`\loop`);
    expect(container.querySelector('a[href^="javascript:"]')).toBeNull();
    expect(container.querySelector("[onclick], [onerror]")).toBeNull();
    expect(explorerKatexOptions.trust).toBe(false);
    expect(Number.isFinite(explorerKatexOptions.maxExpand)).toBe(true);
    expect(Number.isFinite(explorerKatexOptions.maxSize)).toBe(true);
    expect(explorerKatexOptions.maxExpand).toBeGreaterThan(0);
    expect(explorerKatexOptions.maxSize).toBeGreaterThan(0);
  });

  it("renders nested formatting, normalizes bold and preserves GFM tables", async () => {
    const source = [
      "**Markdown bold with *italic* and ~~removed~~**",
      "",
      '<div class="wrapper" style="color:red"><strong id="x" class="y" onclick="window.explorerInjected = true">Outer <em data-x="1">em</em> and <u style="color:blue">under</u> and <b class="b">bold <i>italic</i></b> and <bold>alias</bold> <sub>sub</sub><sup>sup</sup><br class="line">next</strong></div>',
      "",
      "| Name | Value |",
      "| --- | ---: |",
      "| Alpha | **Beta** |",
    ].join("\n");
    const { container } = await openContent(source);

    expect(container.querySelectorAll("b, bold")).toHaveLength(0);
    expect(container.querySelectorAll("strong").length).toBeGreaterThanOrEqual(4);
    expect(screen.getByText("alias", { selector: "strong" })).toBeTruthy();
    expect(container.querySelector("u")?.textContent).toBe("under");
    expect(container.querySelector("sub")?.textContent).toBe("sub");
    expect(container.querySelector("sup")?.textContent).toBe("sup");
    expect(container.querySelector("br")).toBeTruthy();
    expect(container.querySelector("del")?.textContent).toBe("removed");
    container.querySelectorAll("br, strong, em, u, i, sub, sup, del").forEach((element) => {
      expect(element.attributes).toHaveLength(0);
    });
    expect(container.querySelector("[onclick], [onerror], .wrapper, .y, .b, [data-x]")).toBeNull();

    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
      "Name",
      "Value",
    ]);
    expect(within(table).getByRole("cell", { name: "Alpha" })).toBeTruthy();
    expect(within(table).getByRole("cell", { name: "Beta" }).querySelector("strong")).toBeTruthy();
  });

  it("preserves ordered list starts and scoped, bidirectional footnote links", async () => {
    const source = [
      "5. Fifth",
      "6. Sixth",
      "",
      "First reference[^note] and repeated reference[^note].",
      "",
      "[^note]: Footnote text.",
    ].join("\n");
    const { container } = await openContent(source);
    const list = screen.getByText("Fifth").closest("ol");
    expect(list?.getAttribute("start")).toBe("5");
    const references = Array.from(container.querySelectorAll<HTMLAnchorElement>("a[data-footnote-ref]"));
    const backlinks = Array.from(container.querySelectorAll<HTMLAnchorElement>("a[data-footnote-backref]"));
    expect(references).toHaveLength(2);
    expect(backlinks).toHaveLength(2);
    const target = (link: HTMLAnchorElement) => {
      const href = link.getAttribute("href") ?? "";
      expect(href.startsWith("#")).toBe(true);
      expect(link.hasAttribute("target")).toBe(false);
      return document.getElementById(decodeURIComponent(href.slice(1)));
    };
    const footnote = target(references[0]);
    expect(footnote?.tagName).toBe("LI");
    expect(footnote?.textContent).toContain("Footnote text.");
    expect(target(references[1])).toBe(footnote);
    expect(target(backlinks[0])).toBe(references[0]);
    expect(target(backlinks[1])).toBe(references[1]);
    for (const reference of references) {
      expect(reference.id.startsWith("user-content-")).toBe(true);
      const label = document.getElementById(reference.getAttribute("aria-describedby") ?? "");
      expect(label?.textContent).toBe("Footnotes");
    }
  });

  it("resolves ordinary fragments within the current document", async () => {
    const source = [
      '<a id="note">Target</a> <a id="café">Unicode target</a>',
      "",
      "[jump](#note) [encoded](#caf%C3%A9) [missing](#missing)",
      "",
      "[external](https://example.com/#note)",
    ].join("\n");
    await openContent(source);

    for (const [name, target] of [["jump", "Target"], ["encoded", "Unicode target"]]) {
      const link = screen.getByRole("link", { name });
      const href = link.getAttribute("href") ?? "";
      expect(href.startsWith("#")).toBe(true);
      expect(link.hasAttribute("target")).toBe(false);
      expect(document.getElementById(decodeURIComponent(href.slice(1)))?.textContent).toBe(target);
    }
    expect(screen.getByRole("link", { name: "missing" }).getAttribute("href")).toBe("#missing");
    expect(screen.getByRole("link", { name: "missing" }).hasAttribute("target")).toBe(false);
    expect(screen.getByRole("link", { name: "external" }).getAttribute("target")).toBe("_blank");
  });

  it("keeps unsupported HTML inert, preserves alt text and makes no external requests", async () => {
    const network = vi.fn().mockRejectedValue(new Error("Unexpected external request"));
    vi.stubGlobal("fetch", network);
    const source = [
      'Unsupported <span style="color:red" onclick="window.explorerInjected = true">styled span</span> stays text.',
      "",
      "<script>window.explorerInjected = true</script>",
      "",
      "<style>body { background: url(https://example.com/background.png); }</style>",
      "",
      '<iframe src="https://example.com/embed"></iframe>',
      "",
      '<img src="https://example.com/tracker.png" alt="Tracking pixel" onerror="window.explorerInjected = true">',
      "",
      '<object data="https://example.com/object"></object>',
      "",
      '<embed src="https://example.com/embed">',
      "",
      '<link rel="stylesheet" href="https://example.com/style.css">',
      "",
      '<a href="javascript:alert(1)" onclick="window.explorerInjected = true">unsafe link</a>',
      "",
      "[safe link](https://example.com/safe)",
    ].join("\n");
    const { container } = await openContent(source);

    expect(
      container.querySelector(
        "script, style, iframe, object, embed, img, video, audio, source, link, [onclick], [onerror]",
      ),
    ).toBeNull();
    expect(container.querySelector("[src], [srcset], [poster]")).toBeNull();
    expect((window as unknown as { explorerInjected?: boolean }).explorerInjected).toBeUndefined();
    expect(network).not.toHaveBeenCalled();

    const unsupported = screen.getByText(/Unsupported .* stays text\./, {
      selector: "p[data-passage-kind='paragraph']",
    });
    expect(unsupported.querySelector("span")).toBeNull();
    expect(container.textContent).not.toContain("background");
    expect(container.textContent).not.toContain("window.explorerInjected");

    expect(screen.getByRole("img", { name: "Tracking pixel (image not loaded)" })).toBeTruthy();
    const unsafe = screen.getByText("unsafe link", { selector: "a" });
    expect(unsafe.getAttribute("href") ?? "").toBe("");
    const safe = screen.getByRole("link", { name: "safe link" });
    expect(safe.getAttribute("href")).toBe("https://example.com/safe");
    expect(safe.getAttribute("rel")).toContain("noreferrer");
  });

  it("retains Content naming, explorer controls, switcher placement and keyboard operation", async () => {
    const user = userEvent.setup();
    const fetcher = vi.fn(async () => "# Heading\n\nBody");
    render(<MarkdownStructureExplorer outputs={[output]} fetcher={fetcher} />);

    const heading = await screen.findByRole("heading", { name: "Content", level: 2 });
    expect(screen.getByRole("combobox", { name: "Output" })).toBeTruthy();
    expect(screen.queryByText("Full document")).toBeNull();
    expect(screen.queryByRole("button", { name: "Outline" })).toBeNull();

    const viewGroup = screen.getByRole("group", { name: "Markdown view" });
    expect(within(viewGroup).getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Structure",
      "Content",
    ]);
    expect(heading.compareDocumentPosition(viewGroup) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const contentButton = within(viewGroup).getByRole("button", { name: "Content" });
    contentButton.focus();
    await user.keyboard("{Enter}");
    expect(contentButton.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Structure" }).getAttribute("aria-pressed")).toBe("false");
    expect(await screen.findByRole("heading", { name: "Heading" })).toBeTruthy();

    const structureButton = screen.getByRole("button", { name: "Structure" });
    structureButton.focus();
    await user.keyboard("{Enter}");
    expect(structureButton.getAttribute("aria-pressed")).toBe("true");
  });
});
