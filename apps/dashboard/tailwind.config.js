/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-ibm-plex-sans)", "system-ui", "-apple-system", "sans-serif"],
        mono: ["var(--font-jetbrains-mono)", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      colors: {
        obsidian: {
          canvas: "#09090B",
          panel: "#101013",
          elevated: "#17171C",
          border: "#24242B",
          hover: "#363640",
        },
      },
    },
  },
  plugins: [],
};
