#define _XOPEN_SOURCE 700
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/mman.h>

struct register_info {
    off_t address;
    const char *name;
};

static int read_register(int fd, long page_size, off_t address, uint32_t *value)
{
    off_t base = address & ~((off_t)page_size - 1);
    void *map = mmap(NULL, (size_t)page_size, PROT_READ, MAP_SHARED, fd, base);

    if (map == MAP_FAILED)
        return -1;
    *value = *(volatile const uint32_t *)((const char *)map + address - base);
    munmap(map, (size_t)page_size);
    return 0;
}

int main(void) {
    const struct register_info registers[] = {
        {0x03000024, "SYS_CFG_SOC_VER"},
        {0x02000380, "A_GPIO_POW_MOD_SEL"},
        {0x02000384, "A_GPIO_POW_MS_CTL"},
        {0x02000388, "A_GPIO_POW_VAL"},
        {0x02000390, "A_PIO_POW_CTRL"},
        {0x02000040, "B_GPIO_POW_MOD_SEL"},
        {0x02000048, "B_GPIO_POW_VAL"},
        {0x02000070, "B_PIO_POW_CTRL"},
        {0x04022144, "SMHC2_REG_SAMP_DL"},
        {0x02002d20, "CCU_SMHC2_CLK"},
        {0x04022004, "SMHC2_REG_CLKCR"},
        {0x0402205c, "SMHC2_REG_NTSR"},
        {0x04022104, "SMHC2_REG_SFC"},
        {0x04022140, "SMHC2_REG_DRV_DL"},
    };
    uint32_t values[sizeof(registers) / sizeof(registers[0])];
    int fd = open("/dev/mem", O_RDONLY | O_SYNC);
    if (fd < 0) { perror("open /dev/mem"); return 1; }
    long page_size = sysconf(_SC_PAGESIZE);
    if (page_size <= 0) { close(fd); return 1; }

    for (unsigned i = 0; i < sizeof(registers) / sizeof(registers[0]); ++i) {
        if (read_register(fd, page_size, registers[i].address, &values[i])) {
            perror("mmap register");
            close(fd);
            return 1;
        }
        printf("%s @ 0x%08lx = 0x%08x\n", registers[i].name,
               (unsigned long)registers[i].address, values[i]);
    }

    switch (values[0] & 0x7) {
    case 0:
        printf("active PIO layout: A; PC detect bit=%u (%s)\n",
               (values[3] >> 2) & 1,
               values[3] & (1U << 2) ? "1.8V" : "3.3V");
        break;
    case 1:
        printf("active PIO layout: B; PC detect bit=%u (%s)\n",
               (values[6] >> 4) & 1,
               values[6] & (1U << 4) ? "3.3V" : "1.8V");
        break;
    default:
        printf("active PIO layout: unknown SoC revision %u\n", values[0] & 0x7);
        break;
    }

    close(fd);
    return 0;
}
