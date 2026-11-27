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
#   * Python packages are declared as resources because Homebrew builds without
#     network access. They are the CPython 3.14 macOS arm64 wheels, which is why
#     this formula is arm64-only. requirements.txt stays the source of truth:
#     bump a pin there and here together.
#   * There is no LICENSE file in the repo yet, so `brew audit` fails; add one
#     and replace :cannot_represent.
#   * The repo's ./install script is intentionally NOT run by this formula.
#     Homebrew owns the symlinks in its own prefix; ./install writes to
#     ~/.local/bin, edits ~/.zshrc, and would fight brew over PATH.

class LocalBin < Formula
  include Language::Python::Virtualenv

  desc "Personal CLI scripts: image pipeline, renaming, rsync, DNS, media"
  homepage "https://github.com/qwts/local-bin"
  url "https://github.com/qwts/local-bin.git",
      revision: "20aa51e08cbd8adcad6dbd8a11f3d435ba1dc8d7"
  version "0.2.1"
  license :cannot_represent

  depends_on arch: :arm64
  depends_on "python@3.14"
  # m3u8-grabber builds a Tkinter UI; Homebrew ships Tk as its own formula.
  depends_on "python-tk@3.14"

  resource "certifi" do
    url "https://files.pythonhosted.org/packages/6d/39/5eec3296860b94ac20bb8ed807725b88f6adfab3f343df592afd975f5f86/certifi-2026.11.20-py3-none-any.whl"
    sha256 "7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f"
  end

  resource "charset-normalizer" do
    url "https://files.pythonhosted.org/packages/de/f4/8a4dd59b77e505ce3fbfd27bf3cafedf27ef946bfd6b4c074f0d4a705fc9/charset_normalizer-3.5.3-cp314-cp314-macosx_10_15_universal2.whl"
    sha256 "8231365b03b702b516aad35c9515694177ac31c9dc6240326f07308a4c45c708"
  end

  resource "idna" do
    url "https://files.pythonhosted.org/packages/58/a2/bb081bab032533a855d44de1d56f8e8426114ff1ba5d1f07a438a0a654f8/idna-3.20-py3-none-any.whl"
    sha256 "ab7ae7122974553370f0bdb919e1a960b2cd1bc1ef0276416d896db81c14582c"
  end

  resource "numpy" do
    url "https://files.pythonhosted.org/packages/18/46/5d1c70b54257a56b3137d6fcc90c6db306f6177c02951eac7ebb42e7e1c7/numpy-2.5.5-cp314-cp314-macosx_11_0_arm64.whl"
    sha256 "7ca51125c76817de53473dae31ddc17213776472761bea9cca68a1a0037a4827"
  end

  resource "pillow" do
    url "https://files.pythonhosted.org/packages/b5/f4/0bf6f1ac9ba7ee2ffe9914aeb410a1035a0c1a3c42f122388d7fc950bc4b/pillow-13.0.0-cp314-cp314-macosx_11_0_arm64.whl"
    sha256 "d9b0a2bee3f3e03e9f29057aedb807dbf1e1d96ee1b9d0f422d9db6c8583271d"
  end

  resource "pillow_heif" do
    url "https://files.pythonhosted.org/packages/5d/ac/a840756910b78b7782acb4b5be132eb5fe49e7c0fa6914a4c9d9e6b71dde/pillow_heif-1.9.0-cp314-cp314-macosx_11_0_arm64.whl"
    sha256 "bc0a3161136ac578e98e5b09d09634209b5e66a7790360676c8c314616a4c084"
  end

  resource "rawpy" do
    url "https://files.pythonhosted.org/packages/f1/b1/dc05bc89e8b4565764e6e95ee898b647071baf9fb4bcbc9f155e3325471b/rawpy-0.28.0-cp314-cp314-macosx_11_0_arm64.whl"
    sha256 "c2aebbd65256a7cf331fc9fdf16f9c7957a0dfb0170770016611bec9265830be"
  end

  resource "requests" do
    url "https://files.pythonhosted.org/packages/a0/f4/c67b0b3f1b9245e8d266f0f112c500d50e5b4e83cb6f3b71b6528104182a/requests-2.34.2-py3-none-any.whl"
    sha256 "2a0d60c172f83ac6ab31e4554906c0f3b3588d37b5cb939b1c061f4907e278e0"
  end

  resource "urllib3" do
    url "https://files.pythonhosted.org/packages/92/9d/c4e665119135114480843e7ab388fa94d8480650450e6f8e26b70d323a4c/urllib3-2.8.0-py3-none-any.whl"
    sha256 "0cf3cae568d36aa9576b28dfb35f11328f1cb974ca7647d9475ebb86c75ac6e3"
  end

  COMMAND_DIRS = %w[images rename files media utils dns].freeze
  # Imported by other scripts, not a command.
  SKIP = %w[trash_util.py].freeze

  def install
    libexec.install "images", "rename", "files", "media", "utils", "dns",
                    "lib", "requirements.txt"
    doc.install "README.md"

    # Stage the declared wheels, then install them with no network access and
    # no index, so the build never reaches PyPI.
    wheels = buildpath/"wheels"
    wheels.mkpath
    resources.each do |resource|
      resource.stage { wheels.install Dir["*.whl"] }
    end

    venv = virtualenv_create(libexec/"venv", "python3.14")
    # virtualenv_create does not install pip into the venv, so install through
    # the base interpreter's pip (pip_install passes --python to the venv).
    venv.pip_install Dir[wheels/"*.whl"]

    # Every Python command must run inside the venv: some shebangs are a
    # hardcoded ~/.bin/.lm-sort-images-venv path, the rest are
    # `#!/usr/bin/env python3`, which would resolve to whatever brew python
    # happens to be on PATH without Pillow installed.
    Dir[*COMMAND_DIRS.map { |dir| libexec/"#{dir}/*" }].sort.each do |entry|
      path = Pathname(entry)
      next unless path.file?
      next if SKIP.include?(path.basename.to_s)

      shebang = path.open(&:gets).to_s
      inreplace path, shebang, "#!#{venv.root}/bin/python3\n" if shebang.match?(/python/)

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
