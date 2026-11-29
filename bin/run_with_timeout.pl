#!/usr/bin/env perl
use strict;
use warnings;
use POSIX qw(:sys_wait_h);

# Portable subprocess timeout wrapper for KleeKaiTE (GPL-3.0).
# Accepts GNU timeout-style arguments: [-s KILL|TERM|INT] <duration>[s|m|h] <cmd> [args...]
# Exits 137 when killed with SIGKILL, or 124 on SIGTERM timeout, matching GNU timeout.

my $sig = 'TERM';
while (@ARGV && $ARGV[0] =~ /^-/) {
    my $opt = shift @ARGV;
    if ($opt eq '-s' || $opt eq '--signal') {
        $sig = shift @ARGV // 'KILL';
    } elsif ($opt =~ /^--signal=(.+)$/) {
        $sig = $1;
    } elsif ($opt eq '--') {
        last;
    }
}

my $dur_raw = shift @ARGV;
die "Usage: run_with_timeout.pl [-s KILL] <seconds>[s] <command> [args...]\n"
    unless defined $dur_raw && @ARGV;

my $seconds = 0;
if ($dur_raw =~ /^([0-9]+(?:\.[0-9]+)?)([smhd]?)$/i) {
    my ($n, $u) = ($1, lc($2 || 's'));
    my %mult = (s => 1, m => 60, h => 3600, d => 86400);
    $seconds = int($n * ($mult{$u} // 1));
    $seconds = 1 if $seconds < 1 && $n > 0;
} else {
    die "Invalid timeout duration: $dur_raw\n";
}

# Prefer native timeout/gtimeout when present on PATH
for my $bin (qw(timeout gtimeout)) {
    my $found = `command -v $bin 2>/dev/null`;
    chomp $found if defined $found;
    if ($found && -x $found) {
        exec($found, '-s', $sig, "${seconds}s", @ARGV);
    }
}

my $pid = fork();
die "fork failed: $!\n" unless defined $pid;

if ($pid == 0) {
    setpgrp(0, 0);
    exec(@ARGV) or exit(127);
}

my $timed_out = 0;
local $SIG{ALRM} = sub {
    $timed_out = 1;
    my $s = uc($sig) eq 'KILL' ? 'KILL' : $sig;
    kill $s, -$pid;
    kill 'KILL', -$pid if uc($sig) eq 'KILL';
};

alarm($seconds);
my $status = 0;
while (1) {
    my $r = waitpid($pid, 0);
    if ($r == $pid) {
        $status = $?;
        last;
    }
    last if $r < 0;
}
alarm(0);

if ($timed_out) {
    exit(uc($sig) eq 'KILL' ? 137 : 124);
}
if ($status & 127) {
    exit(128 + ($status & 127));
}
exit($status >> 8);
