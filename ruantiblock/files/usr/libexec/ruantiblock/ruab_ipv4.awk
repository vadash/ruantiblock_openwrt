function ipv4(s,    octets,i) {
    if (split(s,octets,/[.]/) != 4) return 0
    for (i=1; i<=4; i++)
        if (octets[i] !~ /^(0|[1-9][0-9]*)$/ || octets[i]+0 > 255) return 0
    return 1
}
