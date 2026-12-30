import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConvertWorkspace } from "@/components/workspaces/ConvertWorkspace";
import * as endpoints from "@/lib/api/endpoints";
import { uploadFiles } from "@/lib/api/upload";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/api/endpoints")>(),
  convert: vi.fn(),
  merge: vi.fn(),
  fetchUrl: vi.fn(),
}));
vi.mock("@/lib/api/upload", () => ({ uploadFiles: vi.fn() }));
vi.mock("@/lib/hooks/useJob", () => ({ useJob: () => ({ subscribe: vi.fn(), events: [] }) }));
vi.mock("@/lib/hooks/useToast", () => ({ useToast: () => ({ toast: vi.fn() }) }));
vi.mock("@/lib/hooks/useReducedMotion", () => ({ useReducedMotion: () => true }));

const marker = "=========== Page 1 ================";
let output = "";

beforeEach(() => {
  output = "";
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, text: async () => output })));
  vi.mocked(uploadFiles).mockResolvedValue({
    session_id: "synthetic",
    files: [{ file_id: "input", name: "sample.pdf", relpath: "sample.pdf", size: 8, source_tokens: 2 }],
  });
  vi.mocked(endpoints.convert).mockImplementation(async (request) => {
    output = request.options?.page_separators ? `${marker}\n\nPage text.` : "Page text.";
    return {
      results: [{ file_id: "input", name: "sample.pdf", output_name: "sample.md", output_file_id: "out", status: "done", source_tokens: 10, target_tokens: 5, percent: -50 }],
      converted_count: 1, failed_count: 0, total_source_tokens: 10, total_target_tokens: 5, total_percent: -50,
    };
  });
  vi.mocked(endpoints.merge).mockImplementation(async (request) => {
    output = request.options?.page_separators ? `${marker}\n\nPage text.` : "Page text.";
    return { output_file_id: "out", output_name: "merged.md", source_tokens: 10, target_tokens: 5, percent: -50 };
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("page separator upload workflow", () => {
  it.each([
    { merge: false, enabled: false },
    { merge: false, enabled: true },
    { merge: true, enabled: false },
    { merge: true, enabled: true },
  ])("forwards the option and renders output: $merge / $enabled", async ({ merge, enabled }) => {
    const user = userEvent.setup();
    const { container } = render(<ConvertWorkspace />);
    await user.upload(container.querySelector('input[type="file"]') as HTMLInputElement, new File(["synthetic"], "sample.pdf"));
    await user.click(screen.getByRole("button", { name: "Settings" }));
    const control = screen.getByRole("switch", { name: "Page separators" });
    expect(control.getAttribute("aria-checked")).toBe("false");
    if (enabled) {
      for (let index = 0; index < 30 && document.activeElement !== control; index++) await user.tab();
      expect(document.activeElement).toBe(control);
      await user.keyboard(" ");
      expect(control.getAttribute("aria-checked")).toBe("true");
    }
    if (merge) await user.click(screen.getByRole("switch", { name: "Merge all into single Markdown file" }));
    await user.click(screen.getByRole("button", { name: merge ? "Merge All Files" : "Convert" }));
    const request = merge ? vi.mocked(endpoints.merge) : vi.mocked(endpoints.convert);
    await waitFor(() => expect(request).toHaveBeenCalledOnce());
    const options = request.mock.calls[0][0].options;
    expect(options?.page_separators).toBe(enabled ? true : undefined);
    if (!enabled) expect(options).not.toHaveProperty("page_separators");
    await user.click(await screen.findByRole("button", { name: "Content" }));
    expect(await screen.findAllByText("Page text.")).toHaveLength(3);
    if (enabled) {
      expect(screen.queryAllByText(marker)).toHaveLength(3);
    } else {
      expect(screen.queryByText(marker)).toBeNull();
    }
  });

  it("hides and resets the option when switching to URL mode", async () => {
    const user = userEvent.setup();
    render(<ConvertWorkspace />);
    await user.click(screen.getByRole("button", { name: "Settings" }));
    await user.click(screen.getByRole("switch", { name: "Page separators" }));
    await user.click(screen.getByRole("button", { name: "Input" }));
    expect(screen.queryByRole("switch", { name: "Page separators" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Upload" }));
    expect(screen.getByRole("switch", { name: "Page separators" }).getAttribute("aria-checked")).toBe("false");
  });
});
