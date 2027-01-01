import { forwardRef } from "react";

type PlayerProps = {
  src: string;
};

export const Player = forwardRef<HTMLVideoElement, PlayerProps>(function Player({ src }, ref) {
  return (
    <video
      ref={ref}
      src={src}
      controls
      preload="metadata"
      className="player"
      data-testid="player"
    />
  );
});
