import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, renderHook, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import copy from "@/lib/copy";
import { ConvertWorkspace } from "@/components/workspaces/ConvertWorkspace";
import { FileMatrixRow } from "@/components/convert/FileMatrixRow";
import { FileFlowStream } from "@/components/convert/FileFlowStream";
import { MergeResultPill } from "@/components/convert/MergeResultPill";
import { useConvertRunner, type UseConvertRunnerOptions } from "@/components/convert/useConvertRunner";
import * as endpoints from "@/lib/api/endpoints";

vi.mock("@/components/convert/useConvertRunner", () => ({ useConvertRunner: vi.fn() }));
vi.mock("@/components/convert/InputFileMatrix", () => ({ InputFileMatrix: () => null }));
vi.mock("@/lib/hooks/useReducedMotion", () => ({ useReducedMotion: () => true }));
vi.mock("@/components/convert/ResultClipButton", () => ({
  ResultClipButton: () => React.createElement("button", { "aria-label": "Copy Markdown" }),
  TotalCompressionPill: () => null,
}));
vi.mock("@/components/ui/MarkdownPreviewButton", () => ({
  MarkdownPreviewButton: () => React.createElement("button", { "aria-label": "Preview Markdown" }),
}));

let running: boolean;
const run = vi.fn();

beforeEach(() => {
  running = false;
  vi.mocked(useConvertRunner).mockImplementation((options: UseConvertRunnerOptions) => ({
    sessionId: null,
    convertedMap: {},
    uploadMetaMap: {},
    mergeResult: null,
    inputResult: null,
    error: null,
    setError: vi.fn(),
    running,
    getFileKey: (file: File) => file.name,
    unconvertedFiles: options.files,
    run,
    onFiles: (files: File[]) => options.setFiles(files),
    onRemoveFile: vi.fn(),
    onClearAll: vi.fn(),
    handleCopyAll: vi.fn(),
    setInputResult: vi.fn(),
  }));
});

afterEach(() => cleanup());

describe("conversion workbench", () => {
  it("disables the spinner-free upload action during conversion and retains its status", async () => {
    const user = userEvent.setup();
    const { container, rerender } = render(React.createElement(ConvertWorkspace));
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(fileInput, new File(["content"], "source.txt", { type: "text/plain" }));
    const button = screen.getByRole("button", { name: copy.convertIdle }) as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    running = true;
    rerender(React.createElement(ConvertWorkspace));
    expect(button.disabled).toBe(true);
    expect(button.querySelector("svg")).toBeNull();
    expect(screen.getByRole("status").textContent).toContain(copy.convertingBusy);
    await user.click(button);
    expect(run).not.toHaveBeenCalled();
  });

  it("disables the spinner-free URL action while running, not merely when the URL is empty", async () => {
    const user = userEvent.setup();
    const { rerender } = render(React.createElement(ConvertWorkspace));
    await user.click(screen.getByRole("button", { name: "Input" }));
    const button = screen.getByRole("button", { name: "Fetch & Convert" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    const input = screen.getByRole("textbox", { name: "Web Page or Git Repository URL" });
    await user.type(input, "https://example.com/article");
    expect(button.disabled).toBe(false);
    await user.type(input, "{Enter}");
    expect(run).toHaveBeenCalledOnce();
    run.mockClear();
    running = true;
    rerender(React.createElement(ConvertWorkspace));
    expect(button.disabled).toBe(true);
    expect(button.querySelector("svg")).toBeNull();
    expect(screen.getByRole("status").textContent).toContain(copy.convertingBusy);
    await user.type(input, "{Enter}");
    await user.click(button);
    expect(run).not.toHaveBeenCalled();
  });

  it("prevents synchronous runner reentry and releases the guard after a URL failure", async () => {
    const { useConvertRunner: useActualRunner } = await vi.importActual<typeof import("@/components/convert/useConvertRunner")>(
      "@/components/convert/useConvertRunner",
    );
    let rejectRequest!: (reason: Error) => void;
    const fetchSpy = vi.spyOn(endpoints, "fetchUrl").mockImplementationOnce(
      () => new Promise((_resolve, reject) => { rejectRequest = reject; }),
    ).mockRejectedValueOnce(new Error("second failure"));
    const options: UseConvertRunnerOptions = {
      activeMode: "input", inputUrl: "https://example.com", files: [], setFiles: vi.fn(),
      mergeEnabled: false, includeToc: true, budgetEnabled: false, budgetValue: 100,
      budgetUnit: "KB", recursive: true, extensions: "", stripHeadersFooters: false,
      writeImages: false, pages: "",
    };
    const { result } = renderHook(() => useActualRunner(options));
    act(() => {
      result.current.run();
      result.current.run();
    });
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(result.current.running).toBe(true);
    await act(async () => { rejectRequest(new Error("first failure")); });
    expect(result.current.running).toBe(false);
    expect(result.current.error).toBe("first failure");
    await act(async () => { result.current.run(); });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(result.current.error).toBe("second failure");
    fetchSpy.mockRestore();
  });

  it("shows mixed success and failure without a failed-row percentage or output controls", async () => {
    const { InputFileMatrix } = await vi.importActual<typeof import("@/components/convert/InputFileMatrix")>(
      "@/components/convert/InputFileMatrix",
    );
    const good = new File(["good"], "good.txt");
    const bad = new File(["bad"], "bad.txt");
    const props = {
      files: [good, bad],
      convertedMap: {
        "good.txt": { file_id: "good", name: "good.txt", output_name: "good.md", output_file_id: "out", source_tokens: 100, target_tokens: 75, percent: -25 },
        "bad.txt": { file_id: "bad", name: "bad.txt", output_file_id: "bogus", source_tokens: 100, target_tokens: 0, percent: 100, status: "error" as const, error: "failed" },
      },
      uploadMetaMap: {}, unconvertedFiles: [], mergeMode: false, mergeResult: null,
      running: false, sessionId: "session", getFileKey: (file: File) => file.name,
      onRemoveFile: vi.fn(), onClearAll: vi.fn(),
    };
    const { rerender } = render(React.createElement(InputFileMatrix, props));
    const badRow = screen.getByRole("button", { name: "Remove bad.txt" }).parentElement?.parentElement as HTMLElement;
    expect(within(badRow).getByText("Failed").className).not.toContain("sr-only");
    expect(within(badRow).getByText("bad.txt: Failed").getAttribute("aria-live")).toBe("polite");
    expect(within(badRow).queryByText("+100.0%")).toBeNull();
    expect(within(badRow).queryByText("bad.txt: Converted")).toBeNull();
    expect(within(badRow).queryByRole("button", { name: "Copy Markdown" })).toBeNull();
    expect(screen.getByText("−25.0%")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Preview Markdown" })).toBeTruthy();
    rerender(React.createElement(InputFileMatrix, {
      ...props, mergeMode: true,
      mergeResult: { output_file_id: "merged", output_name: "merged.md", source_tokens: 100, target_tokens: 75, percent: -25 },
    }));
    expect(screen.getByText("bad.txt: Converted")).toBeTruthy();
    expect(screen.queryByText("Failed")).toBeNull();
  });

  it("retains long input and output names and names the download for the output", () => {
    const inputName = `${"source-".repeat(20)}document.txt`;
    const outputName = `${"converted-".repeat(20)}document.md`;
    const file = new File(["content"], inputName);
    render(React.createElement(FileMatrixRow, {
      file,
      fileKey: inputName,
      resultItem: {
        file_id: "source-id", name: inputName, output_name: outputName,
        output_file_id: "output-id", source_tokens: 100, target_tokens: 75, percent: -25,
      },
      isConverting: false,
      isDone: true,
      mergeMode: false,
      sessionId: "session-id",
      onRemoveFile: vi.fn(),
    }));
    expect(screen.getByText(inputName)).toBeTruthy();
    expect(screen.getByText(outputName)).toBeTruthy();
    const download = screen.getByRole("link", { name: `Download ${outputName}` });
    expect(download.hasAttribute("download")).toBe(true);
    expect(download.getAttribute("href")).toContain("output-id");
    expect(screen.getByRole("button", { name: `Remove ${inputName}` })).toBeTruthy();
  });

  it.each([[-25, "−25.0%"], [25, "+25.0%"], [0, "0.0%"]])(
    "displays signed token change %s",
    (percent, expected) => {
      render(React.createElement(FileFlowStream, { converting: false, done: true, percent }));
      expect(screen.getByText(expected)).toBeTruthy();
    },
  );

  it.each([false, true])("updates the same live region through conversion (merge: %s)", (mergeMode) => {
    const props = {
      file: new File(["content"], "source.txt"),
      fileKey: "source.txt",
      isConverting: false,
      isDone: false,
      mergeMode,
      sessionId: "session",
      onRemoveFile: vi.fn(),
    };
    const { rerender } = render(React.createElement(FileMatrixRow, props));
    const liveRegion = screen.getByText("source.txt: Awaiting convert");
    const remove = screen.getByRole("button", { name: "Remove source.txt" }) as HTMLButtonElement;
    expect(liveRegion.getAttribute("aria-live")).toBe("polite");
    expect(liveRegion.getAttribute("aria-atomic")).toBe("true");
    expect(remove.disabled).toBe(false);
    rerender(React.createElement(FileMatrixRow, { ...props, isConverting: true }));
    expect(screen.getByText("source.txt: Converting")).toBe(liveRegion);
    expect(remove.disabled).toBe(true);
    expect(screen.queryByText("Converting...")).toBeNull();
    expect(screen.queryByText("Converting…")).toBeNull();
    rerender(React.createElement(FileMatrixRow, { ...props, isDone: true }));
    expect(screen.getByText("source.txt: Converted")).toBe(liveRegion);
    expect(remove.disabled).toBe(false);
  });

  it.each([false, true])("locks all rows during a run (merge: %s)", async (mergeMode) => {
    const { InputFileMatrix } = await vi.importActual<typeof import("@/components/convert/InputFileMatrix")>(
      "@/components/convert/InputFileMatrix",
    );
    const user = userEvent.setup();
    const completed = new File(["done"], "done.txt");
    const pending = new File(["new"], "new.txt");
    const onRemoveFile = vi.fn();
    const onClearAll = vi.fn();
    const props = {
      files: [completed, pending],
      convertedMap: {
        "done.txt": {
          file_id: "source", name: "done.txt", output_name: "done.md",
          output_file_id: "output", source_tokens: 100, target_tokens: 75, percent: -25,
        },
      },
      uploadMetaMap: {},
      unconvertedFiles: [pending],
      mergeMode,
      mergeResult: null,
      running: true,
      sessionId: "session",
      getFileKey: (file: File) => file.name,
      onRemoveFile,
      onClearAll,
    };
    const { container, rerender } = render(React.createElement(InputFileMatrix, props));
    const buttons = [completed, pending].map((file) => screen.getByRole("button", { name: `Remove ${file.name}` }) as HTMLButtonElement);
    const clearButton = screen.getByRole("button", { name: "Clear all input files" }) as HTMLButtonElement;
    expect(buttons.every((button) => button.disabled)).toBe(true);
    expect(clearButton.disabled).toBe(true);
    await user.click(buttons[0]);
    await user.click(clearButton);
    expect(onRemoveFile).not.toHaveBeenCalled();
    expect(onClearAll).not.toHaveBeenCalled();
    expect(container.querySelectorAll('[aria-live="polite"][aria-atomic="true"]')).toHaveLength(2);
    expect(screen.getByText(`new.txt: Converting`).className).toContain("sr-only");
    expect(screen.queryByText("Converting...")).toBeNull();
    expect(screen.queryByText("Converting…")).toBeNull();
    if (!mergeMode) {
      expect(screen.getByText("done.txt: Converted")).toBeTruthy();
      expect(screen.getByText("−25.0%")).toBeTruthy();
      expect(screen.getByRole("button", { name: "Copy Markdown" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Preview Markdown" })).toBeTruthy();
      const pendingRow = buttons[1].parentElement?.parentElement as HTMLElement;
      expect(within(pendingRow).getByLabelText("Converting")).toBeTruthy();
      expect(within(pendingRow).queryByRole("button", { name: "Copy Markdown" })).toBeNull();
      expect(within(pendingRow).queryByRole("button", { name: "Preview Markdown" })).toBeNull();
    } else {
      expect(screen.getByText("done.txt: Converting")).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Copy Markdown" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Preview Markdown" })).toBeNull();
    }
    rerender(React.createElement(InputFileMatrix, { ...props, running: false }));
    expect(buttons.every((button) => !button.disabled)).toBe(true);
    expect(clearButton.disabled).toBe(false);
    expect(screen.getByText("new.txt: Awaiting convert")).toBeTruthy();
    await user.click(buttons[0]);
    expect(onRemoveFile).toHaveBeenLastCalledWith(0);
    await user.click(buttons[1]);
    expect(onRemoveFile).toHaveBeenLastCalledWith(1);
    await user.click(clearButton);
    expect(onClearAll).toHaveBeenCalledOnce();
  });

  it.each([
    ["an errored result", {
      file_id: "source", name: "source.txt", output_file_id: "output",
      source_tokens: 100, target_tokens: 0, percent: 0, status: "error" as const, error: "failed",
    }],
    ["a result without an output file", {
      file_id: "source", name: "source.txt",
      source_tokens: 100, target_tokens: 0, percent: 0, status: "done" as const,
    }],
  ])("hides actionable controls for %s", (_label, resultItem) => {
    render(React.createElement(FileMatrixRow, {
      file: new File(["content"], "source.txt"),
      fileKey: "source.txt",
      resultItem,
      isConverting: false,
      isDone: true,
      mergeMode: false,
      sessionId: "session",
      onRemoveFile: vi.fn(),
    }));
    expect(screen.queryByRole("button", { name: "Copy Markdown" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Preview Markdown" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Download source.txt" })).toBeNull();
  });

  it("retains merged output copy and preview controls after conversion", () => {
    render(React.createElement(MergeResultPill, {
      files: [new File(["source"], "source.txt")],
      mergeResult: {
        output_file_id: "merged-id", output_name: "merged.md",
        source_tokens: 100, target_tokens: 75, percent: -25,
      },
      sessionId: "session",
    }));
    expect(screen.getByRole("button", { name: "Copy Markdown" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Preview Markdown" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Download merged Markdown file" })).toBeTruthy();
  });
});
