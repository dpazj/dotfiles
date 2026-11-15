return {
  {
    "mrcjkb/rustaceanvim",
    opts = {
      server = {
        default_settings = {
          ["rust-analyzer"] = {
            hover = {
              memoryLayout = {
                enable = true,
                size = "both",
                alignment = "both",
                offset = "both",
                niches = true,
              },
            },
          },
        },
      },
    },
  },
}
