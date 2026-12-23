terraform {
  required_providers {
    runbricks = {
      source = "runbricks/runbricks"
    }
  }
}
provider "runbricks" {
  endpoint = "http://127.0.0.1:8790"
}

resource "runbricks_fleet" "support" {
  name      = "support-us"
  agent     = "support"
  model     = "standard"
  candidate = "brief"
  percent   = 5
}
