# Formula/local-bin.rb
#
# Two ways to use this file:
#
#   A) Separate tap repo (recommended)
#      Put this file at Formula/local-bin.rb in a new repo qwts/homebrew-tap, then:
#        brew tap qwts/tap
#        brew install local-bin
#
#   B) Self-tap this repo
#        brew tap qwts/local-bin https://github.com/qwts/local-bin
#        brew install qwts/local-bin/local-bin
#
# Notes/trade-offs:
#   * qwts/local-bin is private and no tags are pushed to origin, so the source
#     is pinned to a commit and fetched with git (needs your git credentials,
#     e.g. `gh auth setup-git`, and HOMEBREW_NO_INSTALL_FROM_API=1 for the tap).
#     `version` is therefore only a label; the revision is the real pin.
#   * Once tags are pushed, switch to a tarball + sha256 for a reproducible,
#     bottle-able source.
#   * There is no LICENSE file in the repo yet, so `brew audit` fails; add one
#     and replace :cannot_represent.
#   * The repo's ./install script is intentionally NOT run by this formula.
#     Homebrew owns the symlinks in its own prefix; ./install writes to
#     ~/.local/bin, edits ~/.zshrc, and would fight brew over PATH.

class LocalBin < Formula
  desc "Personal CLI scripts: image pipeline, renaming, rsync, DNS, media"
  homepage "https://github.com/qwts/local-bin"
  url "https://github.com/qwts/local-bin.git",
      revision: "20aa51e08cbd8adcad6dbd8a11f3d435ba1dc8d7"
  version "0.2.1"
  license :cannot_represent

  # Scripts are Python 3.11+; the image pipeline needs Pillow/pillow-heif/rawpy/numpy.
  depends_on "python@3.12"

  COMMAND_DIRS = %w[images rename files media utils dns].freeze
  # Imported by other scripts, not a command.
  SKIP = %w[trash_util.py].freeze

  def install
    libexec.install "images", "rename", "files", "media", "utils", "dns",
                    "lib", "requirements.txt"
    doc.install "README.md"

    venv = libexec/"venv"
    python = Formula["python@3.12"].opt_bin/"python3"
    system python, "-m", "venv", venv
    system venv/"bin/pip", "install", "--no-input", "--quiet",
           "--requirement", libexec/"requirements.txt"

    # Every Python command must run inside the venv: some shebangs are a
    # hardcoded ~/.bin/.lm-sort-images-venv path, the rest are
    # `#!/usr/bin/env python3`, which would resolve to whatever brew python
    # happens to be on PATH without Pillow installed.
    Dir[*COMMAND_DIRS.map { |dir| libexec/"#{dir}/*" }].sort.each do |entry|
      path = Pathname(entry)
      next unless path.file?
      next if SKIP.include?(path.basename.to_s)

      shebang = path.open(&:gets).to_s
      inreplace path, shebang, "#!#{venv}/bin/python3\n" if shebang.match?(/python/)

      next unless path.executable?

      bin.install_symlink path
    end
  end

  def caveats
    <<~EOS
      Homebrew owns the command symlinks. Do not run the repo's ./install script
      on a machine using this formula, it writes to ~/.local/bin and ~/.zshrc.

      Runtime dependencies are not pulled in automatically:
        brew install exiftool ffmpeg vlc yt-dlp
      plus LM Studio (lm-sort-images) and Ollama (ollama-vl) if you use those.
    EOS
  end

  test do
    assert_equal "2023-11-14T22:13:20Z", shell_output("#{bin}/epoch-to-iso 1700000000").strip
    assert_equal "Tuesday", shell_output("#{bin}/epoch-to-iso -d 1700000000").strip
    assert_match "usage: cloudflare-dns", shell_output("#{bin}/cloudflare-dns --help 2>&1")
    assert_equal "PIL", shell_output("#{prefix}/libexec/venv/bin/python3 -c 'import PIL; print(PIL.__name__)'").strip
  end
end
