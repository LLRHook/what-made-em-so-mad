import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { ImportPage } from "../routes/ImportPage";

afterEach(() => vi.restoreAllMocks());

it("ignores more drops during a picker upload and allows another try after failure", async () => {
  let fail!: (error: Error) => void;
  const upload = vi.spyOn(api, "uploadVideo")
    .mockImplementationOnce(() => new Promise((_, reject) => { fail = reject; }))
    .mockRejectedValue(new Error("offline"));
  render(<MemoryRouter><ImportPage /></MemoryRouter>);
  const file = new File(["one"], "one.mp4", { type: "video/mp4" });
  const input = screen.getByLabelText(/Drag an MP4/);
  const target = screen.getByText(/Drag an MP4/);
  fireEvent.change(input, { target: { files: [file] } });
  expect(input).toBeDisabled();
  fireEvent.drop(target, { dataTransfer: { files: [file] } });
  expect(upload).toHaveBeenCalledTimes(1);
  fail(new Error("offline"));
  await screen.findByRole("alert");
  expect(input).toBeEnabled();
  fireEvent.drop(target, { dataTransfer: { files: [file] } });
  await screen.findByRole("alert");
  expect(upload).toHaveBeenCalledTimes(2);
});
