import type { Config } from "tailwindcss";

export default {
  content: ["./src/**/*.{ts,tsx}"],
  theme: { extend: { colors: { brand: { DEFAULT: "#5b3df5", dark: "#4327d6", soft: "#eeebfe" } } } },
  plugins: [],
} satisfies Config;
