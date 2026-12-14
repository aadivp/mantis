import type { FC, HTMLAttributes } from "react";

export type HeatwaveProps = Omit<HTMLAttributes<HTMLDivElement>, "color"> & {
  colors?: string[];
  backgroundColor?: string;
  source?: "bottom" | "top" | "left" | "right" | "center";
  tilt?: number;
  spacing?: number;
  spread?: number;
  stretch?: number;
  sharpness?: number;
  heat?: number;
  fill?: number;
  haze?: number;
  shimmer?: number;
  speed?: number;
  grain?: number;
  fade?: number;
  opacity?: number;
  intro?: boolean;
  mouseInteraction?: boolean;
  mouseStrength?: number;
  clickWave?: boolean;
  paused?: boolean;
  dpr?: number;
  className?: string;
};

declare const Heatwave: FC<HeatwaveProps>;
export default Heatwave;
