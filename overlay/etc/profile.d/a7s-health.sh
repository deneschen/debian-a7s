# Keep noninteractive SSH commands, scp and scripts free of banner output.
if [ -n "${PS1-}" ] && [ -t 1 ] && [ -x /usr/local/bin/a7s-health ]; then
    /usr/local/bin/a7s-health --brief 2>/dev/null || :
fi
