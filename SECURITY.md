# Security

Sanguine listens on `127.0.0.1` only. Requests need the right Host header, and every data or
control request also needs a random token issued at each start, so other websites cannot read or
change anything. Programs already running as you can; Sanguine gives them nothing they could not
do themselves.

The optional helper runs as administrator from `C:\Program Files`, where normal programs can't change it.
It listens on a named pipe limited to your account on this PC. Programs already running as you could
ask it to change the same fan, GPU and network settings the dashboard offers, within the same limits.

On Linux the helper is a root service whose files only root can change. It listens on a Unix socket
limited to your account and root, and can't use the network.

To report a problem privately, use **Security > Report a vulnerability** on the GitHub repository.
