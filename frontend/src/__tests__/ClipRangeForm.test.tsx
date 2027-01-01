import { createRef } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ClipRangeForm, type ClipRangeHandle, validateRange } from "../components/ClipRangeForm";

describe("validateRange", () => {
  it("requires non-negative start", () => {
    expect(validateRange(-1, 5, 100)).toMatch(/start/);
  });
  it("requires end > start", () => {
    expect(validateRange(5, 5, 100)).toMatch(/end/);
    expect(validateRange(5, 4, 100)).toMatch(/end/);
  });
  it("rejects start past duration", () => {
    expect(validateRange(120, 130, 100)).toMatch(/past end/);
  });
  it("accepts a valid range", () => {
    expect(validateRange(0, 5, 100)).toBeNull();
    expect(validateRange(0, 5, null)).toBeNull();
  });
});

describe("ClipRangeForm", () => {
  it("renders inputs and a submit button", () => {
    render(<ClipRangeForm onSubmit={() => {}} />);
    expect(screen.getByLabelText(/start \(seconds\)/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/end \(seconds\)/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /export clip/i })).toBeInTheDocument();
  });

  it("shows an alert when range is invalid", async () => {
    const onSubmit = vi.fn();
    render(<ClipRangeForm initialStart={5} initialEnd={5} onSubmit={onSubmit} />);
    await userEvent.click(screen.getByRole("button", { name: /export clip/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/end must be greater/);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("submits values for a valid range", async () => {
    const onSubmit = vi.fn();
    render(<ClipRangeForm initialStart={1} initialEnd={4} onSubmit={onSubmit} />);
    const labels = screen.getByLabelText(/labels/i);
    fireEvent.change(labels, { target: { value: "laughing,returned" } });
    await userEvent.click(screen.getByRole("button", { name: /export clip/i }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      start_seconds: 1,
      end_seconds: 4,
      labels: ["laughing", "returned"],
    });
  });
});

describe("Player markers", () => {
  it("reads the player only on request and preserves typed fields", async () => {
    const submit = vi.fn();
    const jump = vi.fn();
    const position = vi.fn().mockReturnValueOnce(7.1234).mockReturnValueOnce(9.4569);
    render(<ClipRangeForm readPosition={position} onSubmit={submit} onJump={jump} />);
    expect(position).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "Second pass" } });
    await userEvent.click(screen.getByRole("button", { name: "Mark start" }));
    expect(screen.getByLabelText(/End \(/)).toHaveValue(5);
    await userEvent.click(screen.getByRole("button", { name: "Mark end" }));
    await userEvent.click(screen.getByRole("button", { name: "Go to start" }));
    await userEvent.click(screen.getByRole("button", { name: "Go to end" }));
    expect(jump.mock.calls).toEqual([[7.123], [9.457]]);
    expect(position).toHaveBeenCalledTimes(2);
    expect(submit).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Export clip" }));
    expect(submit).toHaveBeenCalledWith(expect.objectContaining({
      start_seconds: 7.123, end_seconds: 9.457, title: "Second pass", mode: "stream_copy_when_possible",
    }));
  });

  it("does not replace existing work if the video is unavailable or a range is invalid", () => {
    const ref = createRef<ClipRangeHandle>();
    render(<ClipRangeForm ref={ref} readPosition={() => undefined} initialStart={3} onSubmit={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Mark start" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/Load the video/);
    act(() => ref.current?.choose(5, 4));
    expect(screen.getByRole("alert")).toHaveTextContent(/greater/);
    expect(screen.getByLabelText(/Start \(/)).toHaveValue(3);
    expect(screen.getByLabelText(/End \(/)).toHaveValue(5);
    expect(screen.getByLabelText("Precise trim")).not.toBeChecked();
  });

  it("loads an exact cut and lets the editor recover previous padding", () => {
    const ref = createRef<ClipRangeHandle>();
    const submit = vi.fn();
    render(<ClipRangeForm ref={ref} onSubmit={submit} />);
    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: "Night" } });
    fireEvent.change(screen.getByLabelText(/Pre-roll/), { target: { value: "1.5" } });
    act(() => ref.current?.choose(10.123, 14.123));
    expect(screen.getByLabelText("Precise trim")).toBeChecked();
    expect(screen.getByLabelText(/Start \(/)).toHaveFocus();
    expect(submit).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Export clip" }));
    expect(submit).toHaveBeenCalledWith(expect.objectContaining({
      start_seconds: 10.123, end_seconds: 14.123, pre_roll_seconds: 0,
      post_roll_seconds: 0, title: "Night", mode: "re_encode",
    }));
    fireEvent.click(screen.getByLabelText("Precise trim"));
    expect(screen.getByLabelText(/Pre-roll/)).toHaveValue(1.5);
    expect(screen.getByLabelText(/Post-roll/)).toHaveValue(3);
  });

  it("keeps marker commands inactive while exporting", () => {
    const read = vi.fn();
    render(<ClipRangeForm readPosition={read} onJump={vi.fn()} busy onSubmit={vi.fn()} />);
    for (const button of screen.getAllByRole("button")) expect(button).toBeDisabled();
    expect(screen.getByLabelText("Precise trim")).toBeDisabled();
    expect(read).not.toHaveBeenCalled();
  });
});


describe("clip boundaries and padding", () => {
  it("permits the final frame but rejects a range beyond the source", () => {
    expect(validateRange(4, 5, 5)).toBeNull();
    expect(validateRange(4, 5.001, 5)).toMatch(/past end/);
  });

  it.each([
    ["Start", ""],
    ["End", ""],
    ["Pre-roll", ""],
    ["Post-roll", ""],
    ["Pre-roll", "-0.01"],
    ["Post-roll", "-1"],
  ])("rejects %s with value '%s' without silently substituting zero", (field, value) => {
    const submit = vi.fn();
    render(<ClipRangeForm onSubmit={submit} />);
    const input = screen.getByLabelText(field + " (seconds)");
    fireEvent.change(input, { target: { value } });
    if (!value) expect(input).toHaveValue(null);
    fireEvent.click(screen.getByRole("button", { name: "Export clip" }));
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(submit).not.toHaveBeenCalled();
  });
});
