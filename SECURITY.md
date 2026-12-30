# Security

Sanguine listens on `127.0.0.1` only. Requests need the right Host header, and every data or
control request also needs a random token issued at each start, so other websites cannot read or
change anything. Programs already running as you can; Sanguine gives them nothing they could not
do themselves.

To report a problem privately, use **Security > Report a vulnerability** on the GitHub repository.
