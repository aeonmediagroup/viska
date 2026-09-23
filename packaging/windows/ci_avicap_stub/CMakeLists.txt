cmake_minimum_required(VERSION 3.21)
project(viska_ci_avicap_stub C)

add_library(avicap32 SHARED avicap_stub.c)
set_target_properties(avicap32 PROPERTIES OUTPUT_NAME AVICAP32)
