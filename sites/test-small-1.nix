{
  site = "test-small-1";
  topology = "small-1";

  node = {
    name = "kun-small-1";
    system = "x86_64-linux";
    targetIdentity = "kun-small-1-blank-vm";
  };

  network = {
    address = "192.0.2.10";
    prefixLength = 24;
    gateway = "192.0.2.1";
    nameservers = [ "192.0.2.53" ];
    interface = "ens3";
  };

  disk = {
    stablePath = "/dev/disk/by-id/virtio-kun-small-1";
    serial = "kun-small-1";
    minimumBytes = 17179869184;
  };

  ssh = {
    user = "root";
    port = 22;
    adminPublicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINZA96eEnLUSocsymSeJnJjhE8Yg1xgyfcVfLWOSddr6 test-admin";
    bootstrapHostPublicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJJfcXXNmnOfeCwimP5+QgOPW3KtnB9Psw4aaC5pvjKC test-bootstrap-host";
  };

  kun = {
    businessAddress = "192.0.2.10";
    namespace = "kun";
    database = "kun";
    ports = {
      http = 80;
      kun = 10584;
      surrealdb = 8000;
      status = 9080;
    };
  };
}
