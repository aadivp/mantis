// The Mantis mark: a pixel mantis head. Two eyes over a jaw that narrows to a point.
// Each string is one row of the 9 x 7 grid; "#" is a filled pixel.
export const MANTIS_PIXELS = [
  "##.....##",
  ".........",
  "#########",
  ".#######.",
  "..#####..",
  "...###...",
  "....#....",
];

export default function Logo({ size = 22, color = "var(--green)" }: { size?: number; color?: string }) {
  return (
    <svg
      width={size}
      height={(size * 7) / 9}
      viewBox="0 0 9 7"
      fill={color}
      shapeRendering="crispEdges"
      aria-hidden="true"
    >
      {MANTIS_PIXELS.flatMap((row, y) =>
        [...row].map((cell, x) =>
          cell === "#" ? <rect key={`${x}-${y}`} x={x + 0.08} y={y + 0.08} width={0.84} height={0.84} /> : null,
        ),
      )}
    </svg>
  );
}
