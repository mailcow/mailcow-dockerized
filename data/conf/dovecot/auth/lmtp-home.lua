-- Pigeonhole locks ~/.dovecot.lda-dupes before the first message is saved.
local lfs = require "lfs"

function mail_user_created(user)
  local home = user.home
  if lfs.attributes(home, "mode") == "directory" then return 0 end
  local domain = assert(home:match("^(/var/vmail/[^/]+)/[^/]+$"))
  for _, dir in ipairs({domain, home}) do
    local ok, err = lfs.mkdir(dir)
    if not ok and lfs.attributes(dir, "mode") ~= "directory" then
      error(err)
    end
  end
  return 0
end
