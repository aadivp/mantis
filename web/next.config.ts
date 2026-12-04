import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // "standalone" bundles only what the server needs, which keeps the Docker image small.
  output: "standalone",
};

export default nextConfig;
