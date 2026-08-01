# Managed by home-bin new-machine/setup-zsh.
# Interactive shell settings go here.
# Re-running setup-zsh will not overwrite this file.

export PATH="${HOME}/.local/bin:${PATH}"

# home-bin command categories (see ~/.bin/README.md)
for _home_bin_dir in "${HOME}/.bin"/{images,rename,files,media}; do
  [[ -d "${_home_bin_dir}" ]] && PATH="${_home_bin_dir}:${PATH}"
done
unset _home_bin_dir
